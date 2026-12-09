"""The settings page, for a computer on your network: http://<pi>:8081/

It runs on its own port (server.setup_port in config.json) and serves only this page (static/settings.html
+ settings.js) and its settings API, so the rest of the dashboard's controls stay reachable from the Pi
itself only (server.host, 127.0.0.1 by default). The settings themselves are listed in app/settings.py."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import secrets
import socket

from flask import Flask, jsonify, redirect, request, send_from_directory

from .config import ROOT
from .settings import SettingsManager, register_routes

STATIC = ROOT / "static"


def lan_addresses(port: int, path: str = "/") -> list[str]:
    """Addresses other computers can use to reach the settings page."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.254.254.254", 1))  # picks the network interface; nothing is actually sent
            ip = s.getsockname()[0]
        if not ip.startswith("127."):
            out.append(f"http://{ip}:{port}{path}")
    except OSError:
        pass
    out.append(f"http://{socket.gethostname()}.local:{port}{path}")
    return out


def create_setup_app(settings: SettingsManager) -> Flask:
    app = Flask(__name__, static_folder=None)
    # Sent with every save, so another web site open in your browser can't change settings behind your back
    # (it can't read this token, and can't add the header without the browser asking this server first).
    form_token = secrets.token_urlsafe(24)

    def check():
        if request.method == "POST" and request.headers.get("X-Settings-Token") != form_token:
            return jsonify(error="This page is out of date - reload it and try again."), 403
        return None

    register_routes(app, settings, "web", check=check)

    @app.get("/api/settings/token")
    def token():
        return jsonify(token=form_token)

    @app.get("/")
    def page():
        return send_from_directory(STATIC, "settings.html")

    @app.get("/settings.js")
    def script():
        return send_from_directory(STATIC, "settings.js")

    @app.get("/soundcloud")
    def old_soundcloud_page():
        return redirect("/#soundcloud")

    @app.after_request
    def no_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Frame-Options"] = "DENY"
        return resp

    return app
