"""SoundCloud: likes, playlists and streams through SoundCloud's api-v2 (what its own web app uses),
the same approach as Pi-Music-Srv.

Set up from a computer on the SoundCloud setup page (app/setup_page.py, http://<pi>:8081/soundcloud):
  - client_id    SoundCloud's web app id (copied from the browser's developer tools); required
  - profile      your profile address or username - whose likes and playlists to show
  - oauth_token  optional: your account's token (the oauth_token cookie), to also see private
                 playlists / likes; with it the profile isn't needed
These are saved in config.json under "soundcloud". When SoundCloud changes its web client_id, a
hidden tab of the dashboard's Chromium loads soundcloud.com and the new one is read from its requests."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import json
import logging
import os
import re
import threading
import time
from urllib.parse import parse_qs, urlparse

import requests

from . import signin_tab
from .browser import BrowserError
from . import list_cache
from .config import ROOT, save_section

log = logging.getLogger(__name__)

API = "https://api-v2.soundcloud.com"
USER_FILE = ROOT / ".cache" / "soundcloud.json"  # who the configured profile / token belongs to
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
           "Origin": "https://soundcloud.com", "Referer": "https://soundcloud.com/"}
LIST_TTL = 60  # in-memory only, so opening a list right after its parent doesn't fetch twice
MAX_LIKES = 2000


class NotConnected(Exception):
    pass


class SetupError(Exception):
    """Bad values on the setup page (shown to the user)."""


def _profile_url(profile: str) -> str:
    p = (profile or "").strip()
    if not p:
        return ""
    if p.startswith("http://") or p.startswith("https://"):
        return p.split("?")[0].rstrip("/")
    if "soundcloud.com/" in p:
        return "https://" + p[p.index("soundcloud.com/"):].split("?")[0].rstrip("/")
    return "https://soundcloud.com/" + p.lstrip("@/").rstrip("/")


class SoundCloud:
    def __init__(self, cfg: dict):
        self.dashboard_url = f"http://127.0.0.1:{int(cfg['server'].get('port', 8080))}/"
        sc = cfg.get("soundcloud") or {}
        self._lock = threading.Lock()
        self.auth = {"client_id": (sc.get("client_id") or "").strip(), "token": (sc.get("oauth_token") or "").strip(),
                     "profile": (sc.get("profile") or "").strip(), "user": None}
        self.error: str | None = None
        self._lists: dict[str, tuple[float, dict]] = {}
        self._tracks: dict[int, dict] = {}  # full track objects (for stream lookup)
        cached = self._load_user()
        if cached.get("for") == self._identity():
            self.auth["user"] = cached.get("user")
        elif self.auth["client_id"]:
            # Set (or changed) by hand in config.json: look the account up in the background.
            threading.Thread(target=self._lookup_quietly, daemon=True, name="soundcloud-user").start()

    # ---------- setup ----------
    def _identity(self) -> str:
        """What the cached account lookup was made for (the token, or else the profile)."""
        return ("token:" + self.auth["token"][-8:]) if self.auth["token"] else ("profile:" + _profile_url(self.auth["profile"]))

    @staticmethod
    def _load_user() -> dict:
        try:
            return json.loads(USER_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_user(self):
        USER_FILE.parent.mkdir(parents=True, exist_ok=True)
        USER_FILE.write_text(json.dumps({"for": self._identity(), "user": self.auth["user"]}), encoding="utf-8")
        try:
            os.chmod(USER_FILE, 0o600)
        except OSError:
            pass

    def _lookup(self, client_id: str, profile: str, token: str) -> dict:
        """Find the account: with a token, whose token it is; otherwise the profile's owner."""
        params = {"client_id": client_id}
        if token:
            r = requests.get(f"{API}/me", params=params, headers={**HEADERS, "Authorization": f"OAuth {token}"}, timeout=15)
            if r.status_code in (401, 403):
                # Is it the client ID or the token? Try the client ID on its own.
                ok = requests.get(f"{API}/resolve", params={**params, "url": "https://soundcloud.com/discover"},
                                  headers=HEADERS, timeout=15).status_code != 401
                raise SetupError("SoundCloud didn't accept the OAuth token" if ok else
                                 "SoundCloud didn't accept the client ID - check that it was copied completely")
        else:
            url = _profile_url(profile)
            if not url:
                raise SetupError("Enter your SoundCloud profile address (or an OAuth token)")
            r = requests.get(f"{API}/resolve", params={**params, "url": url}, headers=HEADERS, timeout=15)
            if r.status_code == 401:
                raise SetupError("SoundCloud didn't accept the client ID - check that it was copied completely")
            if r.status_code == 404:
                raise SetupError(f"No SoundCloud profile found at {url}")
        r.raise_for_status()
        me = r.json()
        if me.get("kind") not in (None, "user") or not me.get("id"):
            raise SetupError("That address isn't a SoundCloud profile (it should look like soundcloud.com/your-name)")
        return {"id": me["id"], "username": me.get("username") or me.get("permalink"), "permalink": me.get("permalink")}

    def _lookup_quietly(self):
        try:
            self.auth["user"] = self._lookup(self.auth["client_id"], self.auth["profile"], self.auth["token"])
            self._save_user()
            self.error = None
        except (SetupError, requests.RequestException) as exc:
            self.error = str(exc)
            log.warning("SoundCloud: %s", exc)

    def configure(self, client_id: str, profile: str, token: str | None) -> dict:
        """From the setup page: check the values with SoundCloud, then save them in config.json.
        token None = keep the saved one; "" = remove it."""
        client_id = (client_id or "").strip()
        profile = (profile or "").strip()
        token = self.auth["token"] if token is None else token.strip()
        if not re.fullmatch(r"[A-Za-z0-9]{20,64}", client_id):
            raise SetupError("That doesn't look like a client ID (it's about 32 letters and numbers)")
        user = self._lookup(client_id, profile, token)
        with self._lock:
            self.auth = {"client_id": client_id, "token": token, "profile": profile, "user": user}
            self._lists.clear()
            list_cache.clear("soundcloud")
            self._tracks.clear()
            self.error = None
            save_section("soundcloud", {"client_id": client_id, "profile": profile, "oauth_token": token})
            self._save_user()
        log.info("SoundCloud: set up for %s%s", user["username"], " (with token)" if token else "")
        return self.status()

    def status(self) -> dict:
        user = self.auth.get("user") or {}
        return {"connected": bool(self.auth.get("client_id") and user.get("id")), "user": user.get("username"),
                "has_token": bool(self.auth.get("token")), "profile": self.auth.get("profile"), "error": self.error}

    def sign_out(self):
        with self._lock:
            self.auth = {"client_id": "", "token": "", "profile": "", "user": None}
            self._lists.clear()
            list_cache.clear("soundcloud")
            save_section("soundcloud", {"client_id": "", "profile": "", "oauth_token": ""})
            USER_FILE.unlink(missing_ok=True)

    # ---------- a new client_id, when SoundCloud changes it ----------
    @staticmethod
    def _capture(found: dict):
        """A request watcher that picks out client_id=... from SoundCloud's API requests."""
        def on_request(p):
            url = p.get("request", {}).get("url", "")
            if "soundcloud.com" in url and "api" in urlparse(url).netloc:
                q = parse_qs(urlparse(url).query)
                if q.get("client_id"):
                    found["client_id"] = q["client_id"][0]
        return on_request

    def _refresh_client_id(self) -> bool:
        """SoundCloud changed its client_id: load soundcloud.com in a hidden tab of the dashboard's Chromium
        and read the new one from its requests (no sign-in needed for that)."""
        log.info("SoundCloud: the client ID stopped working - looking for the new one")
        found: dict = {}
        tab = signin_tab.SignInTab("https://soundcloud.com/discover", self.dashboard_url,
                                   on_request=self._capture(found), background=True)
        try:
            tab.open()
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and not found.get("client_id") and not tab.closed.is_set():
                time.sleep(0.5)
        except BrowserError as exc:
            log.warning("SoundCloud: couldn't look for a new client ID: %s", exc)
            return False
        finally:
            tab.close()
        new = found.get("client_id")
        if not new or new == self.auth.get("client_id"):
            return False
        with self._lock:
            self.auth["client_id"] = new
            save_section("soundcloud", {"client_id": new})
        log.info("SoundCloud: using the new client ID (saved in config.json)")
        return True

    # ---------- API ----------
    def _get(self, url: str, params: dict | None = None, _retry=True) -> dict:
        if not self.status()["connected"]:
            raise NotConnected()
        params = {**(params or {}), "client_id": self.auth["client_id"]}
        headers = dict(HEADERS)
        if self.auth.get("token"):
            headers["Authorization"] = f"OAuth {self.auth['token']}"
        r = requests.get(url if url.startswith("http") else API + url, params=params, headers=headers, timeout=20)
        if r.status_code in (401, 403) and _retry and self._refresh_client_id():
            return self._get(url, params, _retry=False)
        r.raise_for_status()
        return r.json()

    def _paged(self, url: str, params: dict, limit: int) -> list:
        out, data = [], self._get(url, params)
        while True:
            out += data.get("collection", [])
            nxt = data.get("next_href")
            if not nxt or len(out) >= limit:
                return out[:limit]
            data = self._get(nxt)

    def _cached(self, key: str, build):
        hit = self._lists.get(key)
        if hit and time.time() - hit[0] < LIST_TTL:
            return hit[1]
        value = build()
        self._lists[key] = (time.time(), value)
        return value

    def _track(self, t: dict) -> dict:
        self._tracks[t["id"]] = t
        art = t.get("artwork_url") or (t.get("user") or {}).get("avatar_url") or ""
        meta = t.get("publisher_metadata") or {}
        return {"path": f"sc:{t['id']}", "id": t["id"], "source": "soundcloud", "title": t.get("title") or "Untitled",
                "artist": meta.get("artist") or (t.get("user") or {}).get("username", ""), "album": "",
                "duration": round((t.get("full_duration") or t.get("duration") or 0) / 1000) or None,
                "art": art.replace("-large.", "-t500x500.")}

    def _likes(self) -> dict:
        uid = self.auth["user"]["id"]
        items = self._paged(f"/users/{uid}/likes", {"limit": 200}, MAX_LIKES)
        tracks = [self._track(i["track"]) for i in items if i.get("track") and i["track"].get("id")]
        playlists = [i["playlist"] for i in items if i.get("playlist")]
        return {"tracks": tracks, "playlists": playlists}

    def browse(self, path: str = "") -> dict:
        if not self.status()["connected"]:
            raise NotConnected()
        user = (self.auth.get("user") or {}).get("username", "SoundCloud")
        if not path:
            uid = self.auth.get("user", {}).get("id")
            likes = self._cached("likes", self._likes)
            own = self._cached("own", lambda: self._paged(f"/users/{uid}/playlists_without_albums", {"limit": 50}, 500))
            seen, folders = set(), [{"name": "Liked tracks", "path": "likes", "count": len(likes["tracks"])}]
            for p in own + likes["playlists"]:
                if p.get("id") in seen:
                    continue
                seen.add(p["id"])
                art = p.get("artwork_url") or (p.get("user") or {}).get("avatar_url") or ""
                folders.append({"name": p.get("title") or "Playlist", "path": f"pl:{p['id']}",
                                "count": p.get("track_count") or 0, "art": art.replace("-large.", "-t300x300.")})
            return {"path": "", "name": user, "folders": folders, "tracks": []}
        if path == "likes":
            return {"path": path, "name": "Liked tracks", "folders": [], "tracks": self._cached("likes", self._likes)["tracks"]}
        if path.startswith("pl:"):
            pid = path[3:]
            return self._cached(path, lambda: self._playlist(pid, path))
        raise FileNotFoundError(path)

    def _playlist(self, pid: str, path: str) -> dict:
        pl = self._get(f"/playlists/{pid}", {"representation": "full"})
        raw = pl.get("tracks", [])
        # Only the first few tracks come back complete; fetch the rest by id, 50 at a time.
        missing = [t["id"] for t in raw if "title" not in t]
        full = {t["id"]: t for t in raw if "title" in t}
        for i in range(0, len(missing), 50):
            ids = ",".join(str(x) for x in missing[i:i + 50])
            for t in self._get("/tracks", {"ids": ids}):
                full[t["id"]] = t
        tracks = [self._track(full[t["id"]]) for t in raw if t["id"] in full]
        return {"path": path, "name": pl.get("title") or "Playlist", "folders": [], "tracks": tracks}

    # ---------- audio ----------
    def stream(self, track_id: int) -> dict:
        """Signed URL for a track: {"kind": "hls" | "progressive", "url": ...}. The kiosk page plays HLS with
        hls.js straight from SoundCloud's CDN (it allows cross-origin requests), so long mixes start at once."""
        t = self._tracks.get(track_id) or self._get(f"/tracks/{track_id}")
        self._tracks[track_id] = t
        codings = (t.get("media") or {}).get("transcodings") or []
        if not codings:
            raise ValueError("This track can't be streamed (it may be SoundCloud Go+ only)")

        def pick(protocol, mime):
            # Best bitrate first (preset names look like aac_160k / aac_96k / mp3_1_0 / opus_0_0).
            found = [c for c in codings if c.get("format", {}).get("protocol") == protocol and not c.get("snipped")
                     and c.get("format", {}).get("mime_type", "").split(";")[0].strip() == mime]
            return max(found, key=lambda c: int(re.sub(r"\D", "", c.get("preset", "")) or 0), default=None)
        # Progressive MP3 is gone for most tracks now; HLS AAC is what SoundCloud's own player uses.
        # (The "audio/mpegurl" adaptive entry isn't fetchable this way.)
        chosen = (pick("progressive", "audio/mpeg") or pick("hls", "audio/mp4") or pick("hls", "audio/mpeg")
                  or pick("hls", "audio/ogg"))
        if not chosen:
            raise ValueError("No playable format for this track (it may be SoundCloud Go+ only)")
        params = {}
        if t.get("track_authorization"):
            params["track_authorization"] = t["track_authorization"]
        url = self._get(chosen["url"], params)["url"]
        return {"kind": chosen["format"]["protocol"], "url": url}
