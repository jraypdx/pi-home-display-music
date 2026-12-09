"""Settings you can change while the display runs, from two places:
  - the touchscreen: the Settings button on the home screen (static/app.js, "settings" popup)
  - a computer on your network: the settings page, http://<pi>:8081/ (static/settings.html)

FIELDS below is the one list both pages are built from. A new setting added here shows up on BOTH pages;
give it "scope": "web" to keep it off the touchscreen (for long values like addresses and secrets).
Changes are saved in config.json and applied straight away (no restart).

Not editable here on purpose: location.latitude/longitude, timezone, music_folder, chromium_path, server."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import copy
import logging
import re
import threading

import requests

from .config import save_values

log = logging.getLogger(__name__)

# Sections, in page order. "note" is shown under the title (HTML; {redirect_uri} is filled in).
SECTIONS = [
    {"id": "weather", "title": "Weather"},
    {"id": "clock", "title": "Clock & touch"},
    {"id": "calendar", "title": "Calendar"},
    {"id": "screen", "title": "Night-time screen off",
     "note": "Turns the screen off at night. Touching the dark screen wakes it for a few minutes."},
    {"id": "calendars", "title": "Google calendars", "scope": "web",
     "note": "In Google Calendar on a computer: Settings &rarr; your calendar &rarr; <b>Integrate calendar</b> &rarr; "
             "copy <b>Secret address in iCal format</b>. Treat it like a password. "
             "Leave a calendar's color off to use the appointment / all-day colors."},
    {"id": "spotify", "title": "Spotify", "scope": "web",
     "note": "Needs Spotify Premium and a free app from "
             "<a href='https://developer.spotify.com/dashboard' target='_blank' rel='noopener'>developer.spotify.com/dashboard</a> "
             "(tick <b>Web API</b> and <b>Web Playback SDK</b>) with this Redirect URI: <code>{redirect_uri}</code>. "
             "Then sign in on the display's Spotify tab. Changing the client ID signs the display out of Spotify."},
    {"id": "soundcloud", "title": "SoundCloud", "scope": "web",
     "note": "Checked with SoundCloud when you save. See <b>Finding the SoundCloud client ID</b> below."},
]

# type: text | password (never sent to the page; empty = keep) | number | bool | choice | color | time | list
FIELDS = [
    {"key": "location.name", "section": "weather", "type": "text", "label": "Location", "required": True,
     "help": "A city, e.g. \"Denver, CO\""},
    {"key": "units", "section": "weather", "type": "choice", "label": "Units",
     "options": [["imperial", "°F, mph"], ["metric", "°C, km/h"]]},
    {"key": "weather_refresh_minutes", "section": "weather", "type": "number", "label": "Check the weather every",
     "unit": "min", "min": 5, "max": 120, "step": 5},

    {"key": "clock_24h", "section": "clock", "type": "bool", "label": "24-hour clock"},
    {"key": "idle_return_seconds", "section": "clock", "type": "number", "label": "Go back to Today after",
     "help": "seconds without a touch", "unit": "s", "min": 30, "max": 1800, "step": 30},

    {"key": "calendar_refresh_minutes", "section": "calendar", "type": "number", "label": "Check calendars every",
     "unit": "min", "min": 1, "max": 120, "step": 1},
    {"key": "event_colors.appointment", "section": "calendar", "type": "color", "label": "Appointment color"},
    {"key": "event_colors.all_day", "section": "calendar", "type": "color", "label": "All-day event color"},

    {"key": "display_schedule.enabled", "section": "screen", "type": "bool", "label": "Turn the screen off at night"},
    {"key": "display_schedule.off", "section": "screen", "type": "time", "label": "Screen off at"},
    {"key": "display_schedule.on", "section": "screen", "type": "time", "label": "Screen on at"},
    {"key": "display_schedule.wake_minutes", "section": "screen", "type": "number", "label": "A touch wakes it for",
     "unit": "min", "min": 1, "max": 60, "step": 1},

    {"key": "calendars", "section": "calendars", "type": "list", "label": "Calendars", "scope": "web", "max_items": 20,
     "item": [
         {"key": "name", "type": "text", "label": "Name", "required": True},
         {"key": "ics_url", "type": "text", "label": "Secret iCal address", "required": True, "url": True},
         {"key": "color", "type": "color", "label": "Own color", "optional": True},
     ]},

    {"key": "spotify.client_id", "section": "spotify", "type": "text", "label": "Client ID", "scope": "web"},
    {"key": "spotify.client_secret", "section": "spotify", "type": "password", "label": "Client secret", "scope": "web"},

    {"key": "soundcloud.client_id", "section": "soundcloud", "type": "text", "label": "Client ID", "scope": "web",
     "help": "about 32 letters and numbers"},
    {"key": "soundcloud.profile", "section": "soundcloud", "type": "text", "label": "Your profile address", "scope": "web",
     "help": "e.g. soundcloud.com/your-name - whose likes and playlists to show"},
    {"key": "soundcloud.oauth_token", "section": "soundcloud", "type": "password", "label": "OAuth token", "scope": "web",
     "help": "optional - only for private playlists and likes"},
]

SCOPES = ("display", "web")
_FIELD = {f["key"]: f for f in FIELDS}
_HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class Invalid(ValueError):
    pass


def _in_scope(item: dict, scope: str) -> bool:
    return scope == "web" or item.get("scope", "both") != "web"


def _get(cfg: dict, key: str):
    node = cfg
    for part in key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _set(cfg: dict, key: str, value):
    *parents, last = key.split(".")
    node = cfg
    for p in parents:
        if not isinstance(node.get(p), dict):
            node[p] = {}
        node = node[p]
    node[last] = value


def _clean(f: dict, value):
    """Check one value from a page and return it in the form config.json keeps it."""
    t = f["type"]
    if t in ("text", "password"):
        if not isinstance(value, str):
            raise Invalid("Should be text")
        value = value.strip()
        if len(value) > 2000:
            raise Invalid("Too long")
        if f.get("required") and not value:
            raise Invalid("Can't be empty")
        if f.get("url") and not value.lower().startswith(("http://", "https://", "webcal://")):
            raise Invalid("Should be an address starting with https://")
        return value
    if t == "bool":
        if not isinstance(value, bool):
            raise Invalid("Should be on or off")
        return value
    if t == "choice":
        if value not in [o[0] for o in f["options"]]:
            raise Invalid("Pick one of the options")
        return value
    if t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Invalid("Should be a number")
        if not f["min"] <= value <= f["max"]:
            raise Invalid(f"Should be between {f['min']} and {f['max']}")
        return int(value) if float(value).is_integer() else value
    if t == "color":
        if f.get("optional") and value in (None, ""):
            return None
        if not isinstance(value, str) or not _COLOR.fullmatch(value):
            raise Invalid("Should be a color like #0894D4")
        return value.upper()
    if t == "time":
        if not isinstance(value, str) or not _HHMM.fullmatch(value):
            raise Invalid("Should be a time like 06:00")
        return value
    if t == "list":
        if not isinstance(value, list):
            raise Invalid("Should be a list")
        if len(value) > f.get("max_items", 50):
            raise Invalid(f"At most {f['max_items']}")
        out = []
        for n, item in enumerate(value, 1):
            if not isinstance(item, dict):
                raise Invalid("Should be a list")
            row = {}
            for sub in f["item"]:
                try:
                    row[sub["key"]] = _clean(sub, item.get(sub["key"], None if sub["type"] == "color" else ""))
                except Invalid as exc:
                    raise Invalid(f"#{n} {sub['label']}: {exc}") from None
            out.append(row)
        return out
    raise Invalid("Unknown kind of setting")


class SettingsManager:
    """Reads, checks, saves and applies settings. `cfg` is the live config dict the services were built from."""

    def __init__(self, cfg: dict, soundcloud=None, spotify=None):
        self.cfg = cfg
        self.soundcloud = soundcloud
        self.spotify = spotify
        self.version = 1  # goes up on every save, so the dashboard knows to reload its settings
        self.listeners = []  # fn(changed_keys: set[str]), called after a save
        self.web_urls = None  # fn() -> addresses of the web settings page (shown in the touchscreen popup)
        self._lock = threading.Lock()

    def schema(self, scope: str) -> dict:
        redirect = self.spotify.redirect_uri if self.spotify else ""
        sections = [{**s, "note": s.get("note", "").replace("{redirect_uri}", redirect)}
                    for s in SECTIONS if _in_scope(s, scope)]
        return {"sections": sections, "fields": [f for f in FIELDS if _in_scope(f, scope)]}

    def values(self, scope: str) -> dict:
        out = {}
        for f in FIELDS:
            if not _in_scope(f, scope):
                continue
            v = self._current(f["key"])
            # Secrets never leave the display; the page only learns whether one is saved.
            out[f["key"]] = {"set": bool(v)} if f["type"] == "password" else copy.deepcopy(v)
        return out

    def status(self, scope: str) -> dict:
        """Extra, read-only information shown next to the settings."""
        if scope != "web":
            return {"web_urls": self.web_urls() if self.web_urls else []}
        st = {}
        if self.soundcloud:
            st["soundcloud"] = self.soundcloud.status()
        if self.spotify:
            sp = self.spotify.status()
            st["spotify"] = {k: sp.get(k) for k in ("configured", "connected", "user")}
        return st

    def _current(self, key: str):
        if key.startswith("soundcloud.") and self.soundcloud:
            a = self.soundcloud.auth  # SoundCloud keeps its own copy (it can update the client ID by itself)
            return {"soundcloud.client_id": a.get("client_id"), "soundcloud.profile": a.get("profile"),
                    "soundcloud.oauth_token": a.get("token")}[key] or ""
        v = _get(self.cfg, key)
        if v is None and _FIELD[key]["type"] in ("text", "password"):
            return ""
        return v

    def update(self, payload: dict, scope: str) -> dict:
        """Check and save the settings in `payload` ({key: value}, only the ones that changed is fine).
        Returns {"changed": [...]}; raises Invalid with .errors ({key: message}) if anything is wrong,
        in which case nothing is saved."""
        if scope not in SCOPES or not isinstance(payload, dict):
            raise ValueError("bad request")
        errors, values = {}, {}
        for key, value in payload.items():
            f = _FIELD.get(key)
            if not f or not _in_scope(f, scope):
                errors[key] = "This setting can't be changed here"
                continue
            try:
                values[key] = _clean(f, value)
            except Invalid as exc:
                errors[key] = str(exc)
        if errors:
            raise _errors(errors)

        with self._lock:
            changed = {k: v for k, v in values.items() if v != self._current(k)}
            # Passwords: the page sends one only when it's typed in (replace) or removed ("").
            if not changed:
                return {"changed": []}

            self._check_location(changed, errors)
            if errors:
                raise _errors(errors)

            sc_keys = {k for k in changed if k.startswith("soundcloud.")}
            if sc_keys:
                self._apply_soundcloud(changed, errors)  # checks with SoundCloud and saves its own section
                if errors:
                    raise _errors(errors)
            rest = {k: v for k, v in changed.items() if k not in sc_keys}
            if rest:
                save_values(rest)
                for k, v in rest.items():
                    _set(self.cfg, k, v)
            self.version += 1
            log.info("Settings changed (%s): %s", scope, ", ".join(sorted(changed)))

        for fn in self.listeners:
            try:
                fn(set(changed))
            except Exception:  # noqa: BLE001
                log.exception("Applying settings failed")
        return {"changed": sorted(changed)}

    def _check_location(self, changed: dict, errors: dict):
        if "location.name" not in changed:
            return
        from .weather import WeatherService
        probe = WeatherService({"location": {"name": changed["location.name"]}})
        try:
            probe._resolve_location()  # noqa: SLF001 - just the place lookup
        except ValueError:
            errors["location.name"] = f"Couldn't find \"{changed['location.name']}\" - try \"City, State\" or \"City, Country\""
        except requests.RequestException as exc:
            log.warning("Settings: couldn't check location (%s); saving it anyway", exc)

    def _apply_soundcloud(self, changed: dict, errors: dict):
        from .soundcloud import SetupError
        get = lambda k: changed.get(k, self._current(k))  # noqa: E731
        client_id, profile = get("soundcloud.client_id"), get("soundcloud.profile")
        token = changed.get("soundcloud.oauth_token")  # None = keep the saved one
        try:
            if not client_id and not profile and not (token if token is not None else self._current("soundcloud.oauth_token")):
                self.soundcloud.sign_out()
            else:
                self.soundcloud.configure(client_id, profile, token)
        except SetupError as exc:
            msg = str(exc)
            key = "profile" if "profile" in msg else "oauth_token" if "token" in msg else "client_id"
            errors["soundcloud." + key] = msg
        except requests.RequestException as exc:
            errors["soundcloud.client_id"] = f"Couldn't reach SoundCloud ({exc.__class__.__name__}) - try again"


def _errors(errors: dict) -> Invalid:
    exc = Invalid("Some settings need fixing")
    exc.errors = errors
    return exc


def register_routes(app, manager: SettingsManager, scope: str, check=None):
    """GET/POST /api/settings/edit on a Flask app. `check()` returns an error response to refuse the request."""
    from flask import jsonify, request

    @app.get("/api/settings/edit", endpoint="settings_edit_get")
    def settings_edit_get():
        refused = check and check()
        if refused:
            return refused
        return jsonify(schema=manager.schema(scope), values=manager.values(scope), status=manager.status(scope),
                       version=manager.version)

    @app.post("/api/settings/edit", endpoint="settings_edit_post")
    def settings_edit_post():
        refused = check and check()
        if refused:
            return refused
        try:
            result = manager.update((request.get_json(silent=True) or {}).get("values") or {}, scope)
        except Invalid as exc:
            return jsonify(error=str(exc), errors=getattr(exc, "errors", {})), 400
        except ValueError:
            return jsonify(error="Bad request"), 400
        return jsonify(**result, values=manager.values(scope), status=manager.status(scope), version=manager.version)
