"""Start the Home Display server.

    python run.py                 # serve (what the Pi runs)
    python run.py --preview       # also open an 800x480 preview in your browser
    python run.py --debug         # auto-reload when Python files change
"""
import argparse
import logging
import os
import threading
import webbrowser

from app.browser import KIOSK_PROFILE, add_widevine_hint
from app.config import load_config
from app.display_power import DisplaySchedule
from app.server import create_app
from app.setup_page import create_setup_app, lan_addresses


def main():
    parser = argparse.ArgumentParser(description="Home Display server")
    parser.add_argument("--host", help="override server.host from config.json")
    parser.add_argument("--port", type=int, help="override server.port from config.json")
    parser.add_argument("--preview", action="store_true", help="open an 800x480 preview in the browser")
    parser.add_argument("--debug", action="store_true", help="Flask dev server with auto-reload")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    host = args.host or cfg["server"].get("host", "127.0.0.1")
    port = args.port or int(cfg["server"].get("port", 8080))
    cfg["server"].update(host=host, port=port)  # the Spotify redirect address uses the real port
    app = create_app(cfg)
    display = DisplaySchedule(cfg)
    app.extensions["home_display_screen"] = display  # /api/display: the page can ask about / wake the screen

    # With --debug the reloader runs this script twice; only the child (WERKZEUG_RUN_MAIN) serves.
    if not args.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        display.start()
        # Let the dashboard's Chromium (started by pi/kiosk.sh once this server answers) find Widevine,
        # which Spotify's player in the dashboard needs.
        add_widevine_hint(KIOSK_PROFILE)
        # SoundCloud setup page for a computer on your network (only that page is served on this port).
        setup_port = cfg["server"].get("setup_port")
        if setup_port:
            from waitress import serve
            setup_app = create_setup_app(app.extensions["home_display_soundcloud"])
            threading.Thread(target=serve, args=(setup_app,), daemon=True, name="setup-page",
                             kwargs={"host": "0.0.0.0", "port": int(setup_port), "threads": 2, "_quiet": True}).start()
            print("SoundCloud setup page: " + "  or  ".join(lan_addresses(int(setup_port))))

    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"
    print(f"Home Display running at {url}")

    # With --debug the reloader re-runs this script in a child; only open the browser once.
    if args.preview and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        threading.Timer(1.5, webbrowser.open, args=(url + "?frame=800x480",)).start()

    if args.debug:
        app.run(host=host, port=port, debug=True)
    else:
        from waitress import serve
        serve(app, host=host, port=port, threads=8)


if __name__ == "__main__":
    main()
