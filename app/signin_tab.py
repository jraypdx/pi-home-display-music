"""SoundCloud / Spotify sign-in, inside the dashboard's own Chromium (no other browser is started).

Their sign-in pages refuse to work inside an iframe on another site (anti-clickjacking), so the page
is opened as a tab of the dashboard's Chromium instead: it covers the dashboard while you sign in,
and the tab is closed - showing the dashboard again - as soon as the sign-in has been read.

Through the DevTools protocol (app/browser.py) this:
  - adds a Cancel button and the on-screen keyboard (static/vkeyboard.js) to the sign-in page;
    its keys come back through a binding and are typed into the page as real key presses,
  - reports the page's requests (SoundCloud's client_id / OAuth token are read from them)."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import json
import logging
import threading
from typing import Callable

from .browser import Browser, BrowserError
from .config import ROOT

log = logging.getLogger(__name__)

KEYBOARD_JS = ROOT / "static" / "vkeyboard.js"

_active: SignInTab | None = None
_active_lock = threading.Lock()


def current() -> SignInTab | None:
    v = _active
    return v if v and not v.closed.is_set() else None


class SignInTab:
    def __init__(self, url: str, dashboard_url: str, on_request: Callable[[dict], None] | None = None,
                 background: bool = False):
        self.url = url
        self.background = background  # a hidden tab (e.g. to fetch SoundCloud's new client_id), not a sign-in
        self.dashboard_url = dashboard_url
        self.on_request = on_request
        self.browser: Browser | None = None
        self.target: str | None = None
        self.tab: str | None = None          # the sign-in tab's session
        self.frames: set[str] = set()        # sessions of frames inside it (SoundCloud's form is one)
        self.closed = threading.Event()
        self.cancelled = False
        self._hooks: list[tuple[str, Callable]] = []
        self._source = KEYBOARD_JS.read_text(encoding="utf-8")

    @property
    def sessions(self) -> set[str]:
        return self.frames | ({self.tab} if self.tab else set())

    def open(self):
        global _active
        if not self.background:
            with _active_lock:
                old, _active = _active, self
            if old and old is not self:
                old.close()
        self.browser = b = Browser.kiosk()
        for method, cb in (("Target.attachedToTarget", self._on_attached), ("Target.detachedFromTarget", self._on_detached),
                           ("Target.targetDestroyed", self._on_destroyed), ("Runtime.bindingCalled", self._on_binding),
                           ("Network.requestWillBeSent", self._on_request)):
            b.on(method, cb)
            self._hooks.append((method, cb))
        threading.Thread(target=lambda: (b.closed.wait(), self.close()), daemon=True).start()
        b.send("Target.setDiscoverTargets", {"discover": True})
        # A new tab in the dashboard's window: it shows in front of the dashboard (unless background).
        self.target = b.send("Target.createTarget", {"url": "about:blank", "background": self.background})["targetId"]
        self.tab = b.send("Target.attachToTarget", {"targetId": self.target, "flatten": True})["sessionId"]
        self._setup(self.tab)
        b.send("Page.navigate", {"url": self.url}, session=self.tab, timeout=20)

    def _setup(self, sid: str, frame: bool = False):
        if self.background:
            steps = [("Network.enable", {}),
                     ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})]
            if frame:
                steps.append(("Runtime.runIfWaitingForDebugger", {}))
            for method, params in steps:
                try:
                    self.browser.send(method, params, session=sid, timeout=5)
                except BrowserError as exc:
                    log.debug("background tab %s: %s", method, exc)
            return
        steps = [("Network.enable", {}), ("Page.enable", {}), ("Runtime.enable", {}),
                 ("Page.setBypassCSP", {"enabled": True}),  # so the keyboard can be added to any page
                 ("Runtime.addBinding", {"name": "__hdKey"}),
                 ("Page.addScriptToEvaluateOnNewDocument", {"source": self._source}),
                 # frames from other sites run separately: set them up too (held until then)
                 ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})]
        if frame:
            steps += [("Runtime.evaluate", {"expression": self._source}), ("Runtime.runIfWaitingForDebugger", {})]
        for method, params in steps:
            try:
                self.browser.send(method, params, session=sid, timeout=5)
            except BrowserError as exc:
                log.debug("sign-in tab %s: %s", method, exc)

    def _on_attached(self, p):
        if p.get("_session") not in self.sessions or not p.get("sessionId"):
            return
        sid = p["sessionId"]
        if (p.get("targetInfo") or {}).get("type") == "iframe":
            self.frames.add(sid)
            threading.Thread(target=self._setup, args=(sid, True), daemon=True).start()
        else:  # e.g. a web worker: let it run, leave it alone
            def release():
                try:
                    self.browser.send("Runtime.runIfWaitingForDebugger", session=sid, timeout=5)
                    self.browser.send("Target.detachFromTarget", {"sessionId": sid}, timeout=5)
                except BrowserError:
                    pass
            threading.Thread(target=release, daemon=True).start()

    def _on_detached(self, p):
        self.frames.discard(p.get("sessionId"))
        if p.get("sessionId") == self.tab:
            self.close()

    def _on_destroyed(self, p):
        if p.get("targetId") == self.target:  # the tab was closed
            self.close()

    def _on_binding(self, p):
        if p.get("name") != "__hdKey" or p.get("_session") not in self.sessions:
            return
        try:
            msg = json.loads(p.get("payload") or "{}")
        except ValueError:
            return
        if msg.get("cancel"):
            self.cancelled = True
            threading.Thread(target=self.close, daemon=True).start()
            return
        try:
            self.browser.type_key(self.tab, msg)  # the tab passes it on to whichever frame has the focus
        except BrowserError as exc:
            log.debug("sign-in key: %s", exc)

    def _on_request(self, p):
        if p.get("_session") in self.sessions and self.on_request:
            self.on_request(p)

    # ---------- for the services ----------
    def navigate(self, url: str):
        self.browser.send("Page.navigate", {"url": url}, session=self.tab, timeout=20)

    def cookies(self) -> list[dict]:
        return self.browser.cookies() if self.browser else []

    def close(self):
        """Close the sign-in tab; the dashboard is shown again."""
        global _active
        if self.closed.is_set():
            return
        self.closed.set()
        b = self.browser
        if b and not b.closed.is_set():
            try:
                if self.target:
                    b.send("Target.closeTarget", {"targetId": self.target}, timeout=5)
                for t in ([] if self.background else b.send("Target.getTargets", timeout=5).get("targetInfos", [])):
                    if t.get("type") == "page" and (t.get("url") or "").startswith(self.dashboard_url):
                        b.send("Target.activateTarget", {"targetId": t["targetId"]}, timeout=5)
                        break
            except BrowserError as exc:
                log.debug("closing sign-in tab: %s", exc)
        for method, cb in self._hooks:
            if b:
                b.off(method, cb)
        if b:
            b.close()
        with _active_lock:
            if _active is self:
                _active = None
