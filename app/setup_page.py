"""The SoundCloud setup page, for a computer on your network: http://<pi>:8081/soundcloud

It runs on its own port (server.setup_port in config.json) and serves only this page, so the rest of
the dashboard's controls stay reachable from the Pi itself only (server.host, 127.0.0.1 by default)."""
from __future__ import annotations  # allows `str | None` hints on Python 3.9 (Raspberry Pi OS Bullseye)

import html
import logging
import secrets
import socket

import requests
from flask import Flask, redirect, request

from .soundcloud import SetupError, SoundCloud

log = logging.getLogger(__name__)


def lan_addresses(port: int) -> list[str]:
    """Addresses other computers can use to reach the setup page."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.254.254.254", 1))  # picks the network interface; nothing is actually sent
            ip = s.getsockname()[0]
        if not ip.startswith("127."):
            out.append(f"http://{ip}:{port}/soundcloud")
    except OSError:
        pass
    out.append(f"http://{socket.gethostname()}.local:{port}/soundcloud")
    return out


CSS = """
:root { color-scheme: light dark; --bg: #f4f6fa; --panel: #fff; --text: #172033; --muted: #5b6577; --line: #dde2ea;
  --accent: #ff5500; --ok: #1f8f4e; --bad: #c62828; --code: #eef1f6; }
@media (prefers-color-scheme: dark) { :root { --bg: #0f141d; --panel: #171e2b; --text: #e9edf4; --muted: #9aa6b8;
  --line: #2a3446; --code: #222b3b; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 16px/1.5 system-ui, "Segoe UI", sans-serif; }
main { max-width: 720px; margin: 0 auto; padding: 28px 16px 48px; }
h1 { font-size: 26px; margin: 0 0 4px; } h2 { font-size: 18px; margin: 26px 0 8px; }
.panel { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 18px 20px; margin-top: 16px; }
label { display: block; font-weight: 600; margin: 14px 0 4px; }
label small { font-weight: 400; color: var(--muted); }
input[type=text], input[type=password] { width: 100%; font: inherit; padding: 10px 12px; border: 1px solid var(--line);
  border-radius: 8px; background: var(--bg); color: var(--text); }
button { margin-top: 18px; font: inherit; font-weight: 600; color: #fff; background: var(--accent); border: 0;
  border-radius: 8px; padding: 10px 20px; cursor: pointer; }
button.ghost { background: none; color: var(--muted); border: 1px solid var(--line); margin-left: 8px; }
.msg { padding: 10px 14px; border-radius: 8px; margin-top: 16px; font-weight: 600; }
.msg.ok { background: color-mix(in srgb, var(--ok) 15%, transparent); color: var(--ok); }
.msg.bad { background: color-mix(in srgb, var(--bad) 15%, transparent); color: var(--bad); }
.muted { color: var(--muted); } code { background: var(--code); padding: 1px 6px; border-radius: 5px; font-size: 14px; }
ol { padding-left: 22px; } li { margin: 4px 0; }
"""


def create_setup_app(soundcloud: SoundCloud) -> Flask:
    app = Flask(__name__)
    form_token = secrets.token_urlsafe(24)  # so another web site can't submit this form behind your back

    def page(message: str = "", ok: bool = True, values: dict | None = None):
        st = soundcloud.status()
        v = values or {"client_id": soundcloud.auth.get("client_id", ""), "profile": soundcloud.auth.get("profile", "")}
        e = lambda s: html.escape(s or "", quote=True)  # noqa: E731
        state = (f"Connected as <b>{e(st['user'])}</b>" + (" (with your OAuth token)" if st["has_token"] else "")
                 if st["connected"] else "Not set up yet")
        if st.get("error") and not st["connected"]:
            state += f" - <span style='color:var(--bad)'>{e(st['error'])}</span>"
        msg = f"<div class='msg {'ok' if ok else 'bad'}'>{e(message)}</div>" if message else ""
        token_note = ("A token is saved. Leave this empty to keep it." if st["has_token"]
                      else "Optional - only needed for private playlists or likes.")
        body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>SoundCloud setup</title>
<style>{CSS}</style></head><body><main>
<h1>SoundCloud for the Home Display</h1>
<p class="muted">{state}</p>{msg}
<form class="panel" method="post" action="/soundcloud" autocomplete="off">
  <input type="hidden" name="form_token" value="{form_token}">
  <label for="client_id">Client ID</label>
  <input type="text" id="client_id" name="client_id" value="{e(v.get('client_id'))}" spellcheck="false" required>
  <label for="profile">Your profile address <small>(e.g. soundcloud.com/your-name - whose likes and playlists to show)</small></label>
  <input type="text" id="profile" name="profile" value="{e(v.get('profile'))}" spellcheck="false">
  <label for="token">OAuth token <small>({token_note})</small></label>
  <input type="password" id="token" name="token" value="" spellcheck="false">
  <button type="submit">Save</button>
  {"<button type='submit' class='ghost' name='remove_token' value='1'>Remove saved token</button>" if st["has_token"] else ""}
</form>
<h2>Finding the client ID</h2>
<ol>
  <li>On this computer, open <a href="https://soundcloud.com" target="_blank" rel="noopener">soundcloud.com</a>
      (signed in or not).</li>
  <li>Open the developer tools (<code>F12</code>, or <code>Ctrl+Shift+I</code> / <code>Cmd+Option+I</code>) and pick the <b>Network</b> tab.</li>
  <li>Reload the page, then type <code>client_id</code> in the Network tab's filter box.</li>
  <li>Click any request to <code>api-v2.soundcloud.com</code>: its address contains <code>client_id=</code> followed by
      about 32 letters and numbers. Copy just those letters and numbers.</li>
</ol>
<h2>Finding the OAuth token (optional)</h2>
<p>Only if you want private playlists and likes too. While signed in on soundcloud.com, in the developer tools open
<b>Application</b> (Chrome/Edge) or <b>Storage</b> (Firefox) &rarr; <b>Cookies</b> &rarr; <code>https://soundcloud.com</code>,
and copy the value of <code>oauth_token</code>. Treat it like a password: it gives access to your account.</p>
<p class="muted">Everything is saved in the display's <code>config.json</code>. When SoundCloud changes its client ID,
the display looks up the new one by itself.</p>
</main></body></html>"""
        return body

    @app.get("/")
    def root():
        return redirect("/soundcloud")

    @app.get("/soundcloud")
    def show():
        return page()

    @app.post("/soundcloud")
    def save():
        f = request.form
        if f.get("form_token") != form_token:
            return page("This form is out of date - reload the page and try again.", ok=False), 400
        values = {"client_id": f.get("client_id", ""), "profile": f.get("profile", "")}
        token = "" if f.get("remove_token") else (f.get("token", "").strip() or None)
        try:
            st = soundcloud.configure(values["client_id"], values["profile"], token)
        except SetupError as exc:
            return page(str(exc), ok=False, values=values), 400
        except requests.RequestException as exc:
            log.warning("SoundCloud setup: %s", exc)
            return page(f"Couldn't reach SoundCloud ({exc.__class__.__name__}) - try again.", ok=False, values=values), 502
        return page(f"Saved. The display now shows {st['user']}'s SoundCloud music.")

    @app.after_request
    def no_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Frame-Options"] = "DENY"
        return resp

    return app
