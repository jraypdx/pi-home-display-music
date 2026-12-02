"""A Chrome DevTools Protocol (CDP) connection to the dashboard's own Chromium (pi/kiosk.sh starts it
with remote debugging on, for this server only - it listens on 127.0.0.1).

Used while signing in to SoundCloud / Spotify, whose sign-in pages are shown in an iframe on the
dashboard (app/framed_signin.py): to let those pages load in an iframe, to read the sign-in from
their requests, and to type the on-screen keyboard's keys into them. Only needs the small
`websocket-client` package, so it works on 32-bit Raspberry Pi OS too."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import itertools
import json
import logging
import os
import queue
import shutil
import sys
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

# pi/kiosk.sh's Chromium profile; it writes the DevTools port into DevToolsActivePort there.
KIOSK_PROFILE = Path(os.environ.get("HOME_DISPLAY_KIOSK_PROFILE", Path.home() / ".config" / "home-display-chromium"))


def find_chromium(configured: str | None = None) -> str | None:
    if configured and Path(configured).exists():
        return configured
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            return path
    if sys.platform == "win32":
        for base in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            for rel in (r"Google\Chrome\Application\chrome.exe", r"Chromium\Application\chrome.exe",
                        r"Microsoft\Edge\Application\msedge.exe"):
                p = Path(base) / rel
                if base and p.exists():
                    return str(p)
    return None


def add_widevine_hint(profile: Path):
    """Raspberry Pi OS's Widevine (libwidevinecdm0, in /opt/WidevineCdm) is found by Chromium through a
    hint file in the user's normal Chromium profile. The dashboard's Chromium uses its own profile, so copy
    the hint into it, or it can't play DRM-protected audio (Spotify)."""
    if not sys.platform.startswith("linux"):
        return
    hint = None
    for found in sorted(Path.home().glob(".config/chromium*/WidevineCdm/latest-component-updated-widevine-cdm")):
        try:
            if Path(json.loads(found.read_text()).get("Path", "")).is_dir():
                hint = found.read_text()
                break
        except (OSError, ValueError):
            continue
    if hint is None and Path("/opt/WidevineCdm/manifest.json").exists():
        hint = json.dumps({"Path": "/opt/WidevineCdm"})
    if hint is None:
        return
    try:
        target = profile / "WidevineCdm" / "latest-component-updated-widevine-cdm"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(hint)
    except OSError as exc:
        log.debug("widevine hint: %s", exc)


def _elf_bits(path: str) -> int | None:
    try:
        with open(os.path.realpath(path), "rb") as f:
            head = f.read(5)
        return {1: 32, 2: 64}.get(head[4]) if head[:4] == b"\x7fELF" else None
    except OSError:
        return None


def widevine_problem(chromium: str | None = None) -> str | None:
    """Why Chromium on this Pi can't load Widevine (Spotify's DRM), as advice for the user; None if no known reason."""
    if not sys.platform.startswith("linux"):
        return None
    base = Path("/opt/WidevineCdm")
    libs = sorted(p.parent.name for p in base.glob("_platform_specific/*/libwidevinecdm.so"))
    if not libs:
        return "Widevine isn't installed: run  sudo apt install libwidevinecdm0  then restart the Pi"
    exe = find_chromium(chromium)
    bits = None
    # /usr/bin/chromium is usually a shell script; look at the real program next to it.
    for cand in ("/usr/lib/chromium/chromium", "/usr/lib/chromium-browser/chromium-browser", exe or ""):
        bits = _elf_bits(cand) if cand else None
        if bits:
            break
    want = {64: "linux_arm64", 32: "linux_arm"}.get(bits)
    if want and want not in libs:
        return (f"Widevine is installed for {', '.join(libs)} but Chromium is {bits}-bit, so it can't use it. "
                "Update the Pi (sudo apt update && sudo apt full-upgrade) to get a matching libwidevinecdm0")
    try:
        if os.sysconf("SC_PAGE_SIZE") == 16384:
            return ("This Pi 5 runs the 16K-page kernel, which Widevine can't load on. Add the line  kernel=kernel8.img  "
                    "to /boot/firmware/config.txt and reboot")
    except (ValueError, OSError):
        pass
    return None


class BrowserError(Exception):
    pass


class Browser:
    """A CDP connection to an already running Chromium (it is never started or closed from here)."""

    def __init__(self, port: int, name: str = "kiosk"):
        self.name = name
        self.ws = None
        self._ids = itertools.count(1)
        self._pending: dict[int, list] = {}
        self._send_lock = threading.Lock()
        self._handlers: dict[str, list] = {}
        self.closed = threading.Event()
        self._events: queue.Queue = queue.Queue()
        try:
            info = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=5).json()
        except (requests.RequestException, ValueError) as exc:
            raise BrowserError(f"can't reach the browser: {exc}") from exc
        try:
            import websocket  # imported here so a missing package can't stop the whole server from starting
        except ImportError as exc:
            raise BrowserError("Missing Python package: run  .venv/bin/pip install -r requirements.txt") from exc
        self.ws = websocket.create_connection(info["webSocketDebuggerUrl"], suppress_origin=True, timeout=None)
        threading.Thread(target=self._reader, daemon=True, name=f"cdp-{name}").start()
        threading.Thread(target=self._dispatch, daemon=True, name=f"cdp-events-{name}").start()

    @classmethod
    def kiosk(cls) -> Browser:
        """Connect to the dashboard's Chromium."""
        try:
            port = int((KIOSK_PROFILE / "DevToolsActivePort").read_text().split()[0])
        except (OSError, ValueError, IndexError) as exc:
            raise BrowserError("The dashboard browser doesn't allow sign-in yet: restart the Pi once "
                               "(after updating pi/kiosk.sh)") from exc
        return cls(port)

    def close(self):
        """Disconnect (the browser itself keeps running)."""
        self.closed.set()
        try:
            if self.ws:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass

    # ---------- CDP plumbing ----------
    def _reader(self):
        while True:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:  # noqa: BLE001  (socket closed)
                self.closed.set()
                self._fail_pending("connection lost")
                return
            if "id" in msg:
                slot = self._pending.pop(msg["id"], None)
                if slot:
                    slot[1] = msg
                    slot[0].set()
            elif "method" in msg:
                params = dict(msg.get("params") or {})
                if "sessionId" in msg:
                    params["_session"] = msg["sessionId"]
                # Handlers may call send(), which needs this thread free to read the reply.
                self._events.put((msg["method"], params))

    def _dispatch(self):
        while not self.closed.is_set():
            try:
                method, params = self._events.get(timeout=1)
            except queue.Empty:
                continue
            for cb in list(self._handlers.get(method, [])):
                try:
                    cb(params)
                except Exception:  # noqa: BLE001
                    log.exception("CDP handler for %s failed", method)

    def _fail_pending(self, why: str):
        for slot in list(self._pending.values()):
            slot[1] = {"error": {"message": why}}
            slot[0].set()
        self._pending.clear()

    def on(self, method: str, callback):
        self._handlers.setdefault(method, []).append(callback)

    def off(self, method: str, callback):
        try:
            self._handlers.get(method, []).remove(callback)
        except ValueError:
            pass

    def send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 20) -> dict:
        if not self.ws or self.closed.is_set():
            raise BrowserError("not connected to the browser")
        msg_id = next(self._ids)
        slot = [threading.Event(), None]
        self._pending[msg_id] = slot
        msg = {"id": msg_id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        try:
            with self._send_lock:
                self.ws.send(json.dumps(msg))
        except Exception as exc:  # noqa: BLE001  (connection closed: the browser went away)
            self._pending.pop(msg_id, None)
            raise BrowserError(f"{method}: browser connection lost") from exc
        if not slot[0].wait(timeout):
            self._pending.pop(msg_id, None)
            raise BrowserError(f"{method} timed out")
        if "error" in slot[1]:
            raise BrowserError(f"{method}: {slot[1]['error'].get('message')}")
        return slot[1].get("result", {})

    def attach_page(self, url_prefix: str) -> str:
        """Session id for the open page whose address starts with url_prefix (the dashboard)."""
        for t in self.send("Target.getTargets").get("targetInfos", []):
            if t.get("type") == "page" and (t.get("url") or "").startswith(url_prefix):
                return self.send("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
        raise BrowserError("the dashboard page isn't open")

    def evaluate(self, expression: str, session: str, timeout: float = 15):
        res = self.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True},
                        session=session, timeout=timeout)
        if res.get("exceptionDetails"):
            raise BrowserError(res["exceptionDetails"].get("exception", {}).get("description")
                               or res["exceptionDetails"].get("text", "script error"))
        return res.get("result", {}).get("value")

    def cookies(self) -> list[dict]:
        return self.send("Storage.getCookies").get("cookies", [])

    def delete_cookies(self, domain_part: str):
        """Forget one site's cookies (e.g. "soundcloud.com"), so the next sign-in starts fresh."""
        gone = [{"name": c["name"], "value": "", "domain": c["domain"], "path": c.get("path", "/"), "expires": 1}
                for c in self.cookies() if domain_part in c.get("domain", "")]
        if gone:  # (an expired cookie is a deleted one)
            self.send("Storage.setCookies", {"cookies": gone}, timeout=5)

    def type_key(self, sid: str, msg: dict):
        """Type one on-screen-keyboard key into the focused field: {"text": "a"} or {"key": "Backspace"}."""
        if msg.get("text"):
            self.send("Input.insertText", {"text": str(msg["text"])[:50]}, session=sid, timeout=5)
        elif msg.get("key") in SPECIAL_KEYS:
            key = msg["key"]
            vk, text = SPECIAL_KEYS[key]
            base = {"key": key, "code": key, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
            down = {**base, "type": "keyDown", "text": text} if text else {**base, "type": "rawKeyDown"}
            self.send("Input.dispatchKeyEvent", down, session=sid, timeout=5)
            self.send("Input.dispatchKeyEvent", {**base, "type": "keyUp"}, session=sid, timeout=5)


SPECIAL_KEYS = {"Backspace": (8, None), "Enter": (13, "\r"), "Tab": (9, None),
                "ArrowLeft": (37, None), "ArrowRight": (39, None)}
