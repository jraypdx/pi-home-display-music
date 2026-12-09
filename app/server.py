import logging

import html
import io
import time

import requests
from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from .calendar_feed import CalendarService
from .config import ROOT
from . import art_cache, list_cache
from .music import MusicLibrary, UnsupportedAudio
from .browser import BrowserError
from .setup_page import lan_addresses
from . import settings as settings_mod
from . import soundcloud as sc_mod
from . import spotify as sp_mod
from .weather import WeatherService

log = logging.getLogger(__name__)
STATIC = ROOT / "static"


def create_app(cfg: dict) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    # Rebuilt when their settings change (see apply_settings below)
    svc = {"weather": WeatherService(cfg), "calendar": CalendarService(cfg)}
    music = MusicLibrary(cfg)
    spotify = sp_mod.Spotify(cfg)
    soundcloud = sc_mod.SoundCloud(cfg)
    app.extensions["home_display_soundcloud"] = soundcloud  # run.py also serves the settings page (app/setup_page.py)
    setup_port = cfg["server"].get("setup_port")

    # ---------- settings (app/settings.py): the Settings popup here, the web page in app/setup_page.py ----------
    settings_mgr = settings_mod.SettingsManager(cfg, soundcloud=soundcloud, spotify=spotify)
    app.extensions["home_display_settings"] = settings_mgr
    if setup_port:
        settings_mgr.web_urls = lambda: lan_addresses(setup_port)

    def apply_settings(changed: set):
        tops = {k.split(".")[0] for k in changed}
        if tops & {"location", "units", "weather_refresh_minutes"}:
            svc["weather"] = WeatherService(cfg)
        if tops & {"calendars", "calendar_refresh_minutes", "event_colors"}:
            svc["calendar"] = CalendarService(cfg)
        if "spotify" in tops:
            old_id = spotify.client_id
            spotify.client_id = (cfg["spotify"].get("client_id") or "").strip()
            spotify.client_secret = (cfg["spotify"].get("client_secret") or "").strip()
            if old_id and old_id != spotify.client_id:
                spotify.sign_out()  # the saved sign-in belongs to the old Spotify app
        if "display_schedule" in tops:
            screen = app.extensions.get("home_display_screen")
            if screen:
                screen.reconfigure(cfg)
    settings_mgr.listeners.append(apply_settings)

    def local_only():
        # Changing settings from this port is for the display itself; other computers use the settings page.
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(error="Use the settings page"), 403
        return None
    settings_mod.register_routes(app, settings_mgr, "display", check=local_only)

    @app.after_request
    def no_cache(resp):
        # The kiosk browser never restarts, so always serve fresh files/data.
        if not request.path.startswith(("/api/music/stream", "/api/music/art", "/api/thumb")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/api/health")
    def health():
        return jsonify(ok=True)

    @app.get("/api/settings")
    def settings():
        return jsonify(
            clock_24h=bool(cfg.get("clock_24h")),
            idle_return_seconds=int(cfg.get("idle_return_seconds", 120)),
            event_colors=cfg.get("event_colors"),
            version=settings_mgr.version,  # changes when settings are saved (here or on the settings page)
        )

    @app.get("/api/weather")
    def get_weather():
        try:
            return jsonify(svc["weather"].get())
        except Exception as exc:  # noqa: BLE001
            log.warning("Weather unavailable: %s", exc)
            return jsonify(error=str(exc)), 502

    @app.get("/api/calendar")
    def get_calendar():
        try:
            return jsonify(svc["calendar"].get())
        except Exception as exc:  # noqa: BLE001
            log.exception("Calendar unavailable")
            return jsonify(error=str(exc)), 502

    @app.post("/api/log")
    def client_log():
        data = request.get_json(force=True, silent=True) or {}
        log.warning("Browser: %s (view=%s)", str(data.get("msg", ""))[:1000], data.get("view"))
        return "", 204

    # ---------- screen (night-time display schedule; see app/display_power.py) ----------
    @app.get("/api/display")
    def display_status():
        screen = app.extensions.get("home_display_screen")
        return jsonify(screen.status() if screen else {"on": True, "woken": False})

    @app.post("/api/display/wake")
    def display_wake():
        screen = app.extensions.get("home_display_screen")
        if screen:
            screen.wake(str((request.get_json(force=True, silent=True) or {}).get("reason", "page"))[:40])
        return "", 204

    # ---------- music ----------
    @app.get("/api/music/browse")
    def music_browse():
        try:
            started = time.monotonic()
            result = music.browse(request.args.get("path", ""))
            took = time.monotonic() - started
            if took > 1:
                log.info("Music: listed %r in %.1fs", result.get("path"), took)
            return jsonify(result)
        except FileNotFoundError:
            return jsonify(error="Folder not found"), 404

    @app.get("/api/music/all")
    def music_all():
        try:
            return jsonify(tracks=music.all_tracks(request.args.get("path", "")))
        except FileNotFoundError:
            return jsonify(error="Folder not found"), 404

    @app.get("/api/music/info")
    def music_info():
        try:
            return jsonify(music.track_info(request.args.get("path", "")))
        except (FileNotFoundError, NotADirectoryError):
            return jsonify(error="File not found"), 404

    @app.get("/api/music/stream")
    def music_stream():
        try:
            path = music.playable(request.args.get("path", ""), force_convert=request.args.get("convert") == "1")
        except (FileNotFoundError, NotADirectoryError):
            return jsonify(error="File not found"), 404
        except UnsupportedAudio as exc:
            log.warning("Can't play %s", exc)
            return jsonify(error=str(exc)), 415
        resp = send_file(path, conditional=True, max_age=0)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/api/music/art")
    def music_art():
        try:
            art = music.art(request.args.get("path", ""))
        except (FileNotFoundError, NotADirectoryError, OSError):
            art = None
        if not art:
            abort(404)
        data, mime = art
        if mime is None:
            return send_file(data, max_age=3600)
        return send_file(io.BytesIO(data), mimetype=mime, max_age=3600)

    @app.get("/api/thumb")
    def thumb():
        # Small cover for the music lists: ?file=<Music folder path> or ?u=<Spotify/SoundCloud picture address>
        try:
            if request.args.get("file"):
                data = art_cache.local(music, request.args["file"])
            else:
                data = art_cache.remote(request.args.get("u", ""))
        except (ValueError, FileNotFoundError):
            abort(404)
        except requests.RequestException as exc:
            log.debug("Thumbnail download failed: %s", exc)
            abort(502)
        if not data:
            abort(404)
        resp = send_file(io.BytesIO(data), mimetype="image/jpeg", max_age=7 * 86400)
        return resp

    # ---------- streaming services (shared error handling) ----------
    def service_call(fn):
        try:
            return jsonify(fn())
        except (sc_mod.NotConnected, sp_mod.NotConnected):
            return jsonify(error="Not signed in", signed_out=True), 401
        except FileNotFoundError:
            return jsonify(error="Not found"), 404
        except (sp_mod.SpotifyError, ValueError, BrowserError) as exc:
            return jsonify(error=str(exc)), 400
        except requests.RequestException as exc:
            log.warning("Streaming service request failed: %s", exc)
            return jsonify(error=f"Couldn't reach the service ({exc.__class__.__name__})"), 502

    def browse_call(name, svc):
        # ?cached=1: the copy saved on disk last time (instant); otherwise ask the service and save the result.
        path = request.args.get("path", "")
        if request.args.get("cached"):
            hit = list_cache.load(name, path)
            return jsonify(hit) if hit else (jsonify(error="Not cached"), 404)

        def fresh():
            data = svc.browse(path)
            list_cache.save(name, path, data)
            return data
        return service_call(fresh)

    # ---------- SoundCloud ----------
    @app.get("/api/soundcloud/status")
    def sc_status():
        # setup_urls: where to set SoundCloud up from a computer (shown on the SoundCloud tab)
        return jsonify({**soundcloud.status(), "setup_urls": lan_addresses(setup_port, "/#soundcloud") if setup_port else []})

    @app.post("/api/soundcloud/signout")
    def sc_signout():
        soundcloud.sign_out()
        return jsonify(soundcloud.status())

    @app.get("/api/soundcloud/browse")
    def sc_browse():
        return browse_call("soundcloud", soundcloud)

    @app.get("/api/soundcloud/stream")
    def sc_stream():
        return service_call(lambda: soundcloud.stream(int(request.args.get("id", "0"))))

    # ---------- Spotify ----------
    @app.get("/api/spotify/status")
    def sp_status():
        return jsonify({**spotify.status(), "setup_urls": lan_addresses(setup_port, "/#spotify") if setup_port else []})

    @app.post("/api/spotify/signin")
    def sp_signin():
        return service_call(lambda: (spotify.start_sign_in(), spotify.status())[1])

    @app.post("/api/spotify/cancel")
    def sp_cancel():
        spotify.cancel_sign_in()
        return jsonify(ok=True)

    @app.post("/api/spotify/signout")
    def sp_signout():
        spotify.sign_out()
        return jsonify(spotify.status())

    @app.get("/api/spotify/callback")
    def sp_callback():
        msg = spotify.finish_sign_in(request.args.get("code"), request.args.get("state"), request.args.get("error"))
        return (f"<!doctype html><meta charset=utf-8><body style='background:#0a0e16;color:#e9edf4;"
                f"font:20px system-ui;display:grid;place-items:center;height:90vh;text-align:center'>"
                f"<div>{html.escape(msg)}</div>")

    @app.get("/api/spotify/token")
    def sp_token():
        # For the dashboard's own Spotify player (Web Playback SDK) on this machine only.
        if request.remote_addr not in ("127.0.0.1", "::1"):
            abort(403)
        return service_call(lambda: {"access_token": spotify.access_token()})

    @app.get("/api/spotify/browse")
    def sp_browse():
        return browse_call("spotify", spotify)

    @app.post("/api/spotify/play")
    def sp_play():
        body = request.get_json(silent=True) or {}
        return service_call(lambda: (spotify.play(body.get("uri", ""), body.get("device_id", "")), {"ok": True})[1])

    return app

