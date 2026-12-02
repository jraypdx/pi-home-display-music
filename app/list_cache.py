"""Disk cache of SoundCloud / Spotify listings (likes, playlists, the library root).

The music page shows the cached copy at once, then asks the service again and replaces it on screen
when the fresh copy arrives (which also updates this cache). Files live in .cache/music/<source>/.
"""
import json
import logging
import os
import re
import shutil

from .config import ROOT

log = logging.getLogger(__name__)
DIR = ROOT / ".cache" / "music"


def _file(source: str, path: str):
    name = re.sub(r"[^A-Za-z0-9_-]", "_", path) if path else "_root"
    return DIR / source / f"{name}.json"


def load(source: str, path: str) -> dict | None:
    try:
        return json.loads(_file(source, path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(source: str, path: str, data: dict):
    f = _file(source, path)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, f)  # never leave a half-written file behind
    except OSError as exc:
        log.warning("Music cache: couldn't save %s/%s: %s", source, path or "(root)", exc)


def clear(source: str):
    """Forget everything cached for a service (on sign-out or a different account)."""
    shutil.rmtree(DIR / source, ignore_errors=True)
