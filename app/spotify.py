"""Spotify: sign in with OAuth (Spotify's page, in a tab of the dashboard's own Chromium), read
playlists / liked songs through the Web API. Playing happens in the dashboard page itself: it runs
Spotify's Web Playback SDK, which makes the display a Spotify Connect device ("Home Display").
Needs Spotify Premium, and Widevine for Chromium (libwidevinecdm0).

config.json:  "spotify": {"client_id": "...", "client_secret": "..."}  from
https://developer.spotify.com/dashboard, with the redirect URI shown on the Spotify tab."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import base64
import json
import logging
import os
import secrets
import threading
import time
from urllib.parse import urlencode

import requests

from . import signin_tab
from .browser import Browser, BrowserError, widevine_problem
from . import list_cache
from .config import ROOT

log = logging.getLogger(__name__)

TOKEN_FILE = ROOT / ".cache" / "spotify.json"
ACCOUNTS = "https://accounts.spotify.com"
API = "https://api.spotify.com/v1"
SCOPES = ("streaming user-read-email user-read-private user-library-read playlist-read-private "
          "playlist-read-collaborative user-read-playback-state user-modify-playback-state")
SIGN_IN_TIMEOUT = 15 * 60
LIST_TTL = 60  # in-memory only, so opening a list right after its parent doesn't fetch twice
MAX_TRACKS = 1000


class NotConnected(Exception):
    pass


class SpotifyError(Exception):
    pass


class Spotify:
    def __init__(self, cfg: dict):
        sp = cfg.get("spotify") or {}
        self.client_id = (sp.get("client_id") or "").strip()
        self.client_secret = (sp.get("client_secret") or "").strip()
        self.chromium = cfg.get("chromium_path")
        port = int(cfg['server'].get('port', 8080))
        self.redirect_uri = f"http://127.0.0.1:{port}/api/spotify/callback"
        self.dashboard_url = f"http://127.0.0.1:{port}/"
        self._lock = threading.Lock()
        self.tok = self._load()
        self.signin: dict = {"active": False, "error": None, "state": None}
        self._tab: signin_tab.SignInTab | None = None
        self._lists: dict[str, tuple[float, dict]] = {}

    # ---------- tokens ----------
    def _load(self) -> dict:
        try:
            return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self):
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(json.dumps(self.tok), encoding="utf-8")
        try:
            os.chmod(TOKEN_FILE, 0o600)
        except OSError:
            pass

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def status(self) -> dict:
        user = self.tok.get("user") or {}
        return {"configured": self.configured, "connected": bool(self.configured and self.tok.get("refresh_token")),
                "user": user.get("name"), "premium": user.get("product") == "premium" if user else None,
                "signing_in": self.signin["active"], "error": self.signin["error"],
                "redirect_uri": self.redirect_uri,
                # advice when Chromium can't play Spotify's protected audio (shown by the dashboard's player)
                "widevine_problem": widevine_problem(self.chromium)}

    def _token_request(self, data: dict) -> dict:
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = requests.post(f"{ACCOUNTS}/api/token", data=data, headers={"Authorization": f"Basic {basic}"}, timeout=20)
        if not r.ok:
            raise SpotifyError(f"Spotify sign-in failed: {r.json().get('error_description', r.text[:200])}")
        return r.json()

    def access_token(self) -> str:
        with self._lock:
            if not self.tok.get("refresh_token"):
                raise NotConnected()
            if self.tok.get("access_token") and self.tok.get("expires_at", 0) > time.time() + 60:
                return self.tok["access_token"]
            j = self._token_request({"grant_type": "refresh_token", "refresh_token": self.tok["refresh_token"]})
            self.tok["access_token"] = j["access_token"]
            self.tok["expires_at"] = time.time() + j.get("expires_in", 3600)
            if j.get("refresh_token"):
                self.tok["refresh_token"] = j["refresh_token"]
            self._save()
            return self.tok["access_token"]

    def api(self, method: str, path: str, **kw):
        r = requests.request(method, path if path.startswith("http") else API + path,
                             headers={"Authorization": f"Bearer {self.access_token()}"}, timeout=20, **kw)
        if r.status_code == 401:  # token revoked/expired early: refresh once
            self.tok["expires_at"] = 0
            r = requests.request(method, path if path.startswith("http") else API + path,
                                 headers={"Authorization": f"Bearer {self.access_token()}"}, timeout=20, **kw)
        if not r.ok:
            try:
                msg = r.json().get("error", {}).get("message") or r.text[:200]
            except ValueError:
                msg = r.text[:200]
            raise SpotifyError(f"Spotify: {msg} ({r.status_code})")
        return r.json() if r.content else {}

    # ---------- sign-in ----------
    def start_sign_in(self):
        """Open Spotify's sign-in page in front of the dashboard (a tab of the dashboard's own Chromium)."""
        if not self.configured:
            raise SpotifyError("Enter your Spotify app's client ID and client secret on the settings page first")
        with self._lock:
            if self.signin["active"]:
                return
            self.signin = {"active": True, "error": None, "state": secrets.token_urlsafe(16)}
        url = f"{ACCOUNTS}/authorize?" + urlencode({
            "client_id": self.client_id, "response_type": "code", "redirect_uri": self.redirect_uri,
            "scope": SCOPES, "state": self.signin["state"], "show_dialog": "true"})
        tab = signin_tab.SignInTab(url, self.dashboard_url)
        try:
            tab.open()
        except BrowserError as exc:
            tab.close()
            self.signin = {"active": False, "error": str(exc), "state": None}
            raise SpotifyError(str(exc)) from exc
        self._tab = tab
        threading.Thread(target=self._wait_sign_in, args=(tab,), daemon=True, name="spotify-signin").start()

    def _wait_sign_in(self, tab: signin_tab.SignInTab):
        try:
            deadline = time.monotonic() + SIGN_IN_TIMEOUT
            while self.signin["active"] and not tab.closed.is_set() and time.monotonic() < deadline:
                time.sleep(0.5)
            if self.signin["active"]:
                self.signin["error"] = "Sign-in was cancelled" if tab.closed.is_set() else "Sign-in timed out"
            else:
                time.sleep(1.5)  # let the "connected" page show for a moment
        finally:
            tab.close()  # back to the dashboard
            self._tab = None
            self.signin["active"] = False

    def cancel_sign_in(self):
        if self._tab:
            self._tab.close()

    def finish_sign_in(self, code: str | None, state: str | None, error: str | None) -> str:
        """OAuth redirect lands here. Returns a message for the sign-in window."""
        try:
            if error:
                raise SpotifyError("Spotify sign-in was declined" if error == "access_denied" else f"Spotify: {error}")
            if not state or state != self.signin.get("state"):
                raise SpotifyError("This sign-in link has expired - tap Connect again")
            j = self._token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri})
            with self._lock:
                self.tok = {"access_token": j["access_token"], "refresh_token": j["refresh_token"],
                            "expires_at": time.time() + j.get("expires_in", 3600)}
            me = self.api("GET", "/me")
            self.tok["user"] = {"name": me.get("display_name") or me.get("id"), "product": me.get("product")}
            self._save()
            self._lists.clear()
            list_cache.clear("spotify")
            log.info("Spotify: signed in as %s (%s)", self.tok["user"]["name"], me.get("product"))
            if me.get("product") != "premium":
                return "Connected - but playing music needs Spotify Premium."
            return "Spotify is connected."
        except (SpotifyError, requests.RequestException) as exc:
            self.signin["error"] = str(exc)
            return str(exc)
        finally:
            self.signin["active"] = False

    def sign_out(self):
        self.cancel_sign_in()
        with self._lock:
            self.tok = {}
            self._lists.clear()
            list_cache.clear("spotify")
            TOKEN_FILE.unlink(missing_ok=True)
        # Forget the sign-in in the browser too, so a different account can sign in.
        try:
            b = Browser.kiosk()
            try:
                b.delete_cookies("spotify.com")
            finally:
                b.close()
        except BrowserError as exc:
            log.debug("Spotify cookies: %s", exc)

    # ---------- library ----------
    def _cached(self, key: str, build):
        hit = self._lists.get(key)
        if hit and time.time() - hit[0] < LIST_TTL:
            return hit[1]
        value = build()
        self._lists[key] = (time.time(), value)
        return value

    def _paged(self, path: str, params: dict, limit: int) -> list:
        out, data = [], self.api("GET", path, params=params)
        while True:
            out += data.get("items", [])
            if not data.get("next") or len(out) >= limit:
                return out[:limit]
            data = self.api("GET", data["next"])

    @staticmethod
    def _cover(images) -> str:
        """The smallest picture that's still big enough for a list thumbnail."""
        images = [i for i in images or [] if i and i.get("url")]
        if not images:
            return ""
        big_enough = [i for i in images if (i.get("width") or 640) >= 120]
        return min(big_enough or images, key=lambda i: i.get("width") or 640)["url"]

    @staticmethod
    def _track(t: dict) -> dict | None:
        if not t or not t.get("uri") or t.get("is_local") or t.get("type", "track") != "track":
            return None
        images = (t.get("album") or {}).get("images") or []
        art = (images[1] if len(images) > 1 else images[0])["url"] if images else ""
        return {"path": f"sp:{t.get('id')}", "uri": t["uri"], "source": "spotify", "title": t.get("name") or "",
                "artist": ", ".join(a.get("name", "") for a in t.get("artists") or []),
                "album": (t.get("album") or {}).get("name", ""),
                "duration": round((t.get("duration_ms") or 0) / 1000) or None, "art": art}

    def browse(self, path: str = "") -> dict:
        if not self.status()["connected"]:
            raise NotConnected()
        if not path:
            def build():
                liked = self.api("GET", "/me/tracks", params={"limit": 1}).get("total", 0)
                pls = self._paged("/me/playlists", {"limit": 50}, 500)
                folders = [{"name": "Liked Songs", "path": "liked", "count": liked}]
                folders += [{"name": p.get("name") or "Playlist", "path": f"pl:{p['id']}", "art": self._cover(p.get("images")),
                             "count": (p.get("tracks") or p.get("items") or {}).get("total", 0)} for p in pls if p]
                return {"path": "", "name": self.tok.get("user", {}).get("name") or "Spotify", "folders": folders, "tracks": []}
            return self._cached("root", build)
        if path == "liked":
            def build():
                items = self._paged("/me/tracks", {"limit": 50}, MAX_TRACKS)
                return {"path": path, "name": "Liked Songs", "folders": [],
                        "tracks": [x for x in (self._track(i.get("track")) for i in items) if x]}
            return self._cached(path, build)
        if path.startswith("pl:"):
            pid = path[3:]

            def build():
                info = self.api("GET", f"/playlists/{pid}", params={"fields": "name"})
                try:
                    items = self._paged(f"/playlists/{pid}/tracks", {"limit": 100}, MAX_TRACKS)
                except SpotifyError as exc:  # newer API name for the same list
                    if not any(code in str(exc) for code in ("(403)", "(404)", "(410)")):
                        raise
                    items = self._paged(f"/playlists/{pid}/items", {"limit": 100}, MAX_TRACKS)
                return {"path": path, "name": info.get("name") or "Playlist", "folders": [],
                        "tracks": [x for x in (self._track(i.get("track") or i.get("item")) for i in items) if x]}
            return self._cached(path, build)
        raise FileNotFoundError(path)

    # ---------- playback ----------
    def play(self, uri: str, device_id: str):
        """Start a song on the dashboard's own Spotify player (the Web Playback SDK device it created)."""
        if self.tok.get("user", {}).get("product") not in (None, "premium"):
            raise SpotifyError("Playing Spotify music needs a Premium account")
        if not device_id:
            raise SpotifyError("The display's Spotify player isn't ready")
        self.api("PUT", "/me/player/play", params={"device_id": device_id}, json={"uris": [uri]})
