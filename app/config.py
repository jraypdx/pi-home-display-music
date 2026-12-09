"""Loads config.json (creating it from config.example.json on first run)."""
import json
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "config.example.json"

DEFAULTS = {
    "location": {"name": "", "latitude": None, "longitude": None},
    "units": "imperial",
    "clock_24h": False,
    "timezone": None,
    "weather_refresh_minutes": 10,
    "calendar_refresh_minutes": 5,
    "idle_return_seconds": 120,
    "event_colors": {"appointment": "#0894D4", "all_day": "#F5A524"},
    "calendars": [],
    "music_folder": None,
    "spotify": {"client_id": "", "client_secret": ""},
    # Entered on the SoundCloud setup page (http://<pi>:8081/soundcloud) or by hand:
    "soundcloud": {"client_id": "", "profile": "", "oauth_token": ""},
    "chromium_path": None,
    "display_schedule": {"enabled": True, "off": "00:00", "on": "06:00", "wake_minutes": 5},
    # setup_port: the SoundCloud setup page, reachable from other computers on your network (null = off)
    "server": {"host": "127.0.0.1", "port": 8080, "setup_port": 8081},
}


def config_path() -> Path:
    return Path(os.environ.get("HOME_DISPLAY_CONFIG", ROOT / "config.json"))


def load_config() -> dict:
    path = config_path()
    if not path.exists() and EXAMPLE.exists():
        shutil.copyfile(EXAMPLE, path)
        print(f"Created {path} from config.example.json - edit it with your location and calendar.")

    user = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            user = json.load(f)

    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    return cfg


def save_section(name: str, values: dict):
    """Update one section of config.json (e.g. "soundcloud"), keeping everything else in the file as it is."""
    save_values({f"{name}.{k}": v for k, v in values.items()})


def save_values(values: dict):
    """Set dotted keys in config.json ({"location.name": "Denver, CO", "units": "metric"}), keeping
    everything else in the file as it is."""
    path = config_path()
    user = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
    for key, value in values.items():
        *parents, last = key.split(".")
        node = user
        for p in parents:
            if not isinstance(node.get(p), dict):
                node[p] = {}
            node = node[p]
        node[last] = value
    _write(path, user)


def _write(path: Path, user: dict):
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(user, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)  # all at once, so a power cut can't leave half a file
