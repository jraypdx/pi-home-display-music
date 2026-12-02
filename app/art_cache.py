"""Small cover-art thumbnails for the music lists, saved in .cache/art/.

Each picture is fetched once (from Spotify / SoundCloud, or read from a local music file), shrunk to a
small JPEG and saved; after that it's served from disk. Pictures that don't exist are remembered for a day
so local files without art aren't re-scanned every time a folder opens.
"""
import hashlib
import io
import logging
import os
import time
from urllib.parse import urlparse

import requests

from .config import ROOT

try:
    from PIL import Image
except ImportError:  # no Pillow: save the pictures at their original size
    Image = None

log = logging.getLogger(__name__)
DIR = ROOT / ".cache" / "art"
SIZE = 160          # px, longest side (shown at ~100px in the list)
QUALITY = 80
MISS_TTL = 24 * 3600
REMOTE_HOSTS = ("scdn.co", "spotifycdn.com", "sndcdn.com")  # Spotify and SoundCloud image servers


class NoArt(Exception):
    """The picture definitely doesn't exist (remembered, unlike a network error)."""


def _shrink(data: bytes) -> bytes:
    if Image is None:
        return data
    try:
        img = Image.open(io.BytesIO(data))
        img.thumbnail((SIZE, SIZE))
        if img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=QUALITY, optimize=True)
        return out.getvalue()
    except Exception as exc:  # not an image Pillow understands: keep it as it is
        log.debug("Art: couldn't shrink a picture: %s", exc)
        return data


def get(key: str, fetch) -> bytes | None:
    """The thumbnail for key, from disk or else fetch() (returns the full-size bytes or raises NoArt)."""
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()
    f, miss = DIR / f"{h}.jpg", DIR / f"{h}.none"
    try:
        return f.read_bytes()
    except OSError:
        pass
    try:
        if time.time() - miss.stat().st_mtime < MISS_TTL:
            return None
    except OSError:
        pass
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        data = _shrink(fetch())
    except NoArt:
        miss.touch()
        return None
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, f)
        miss.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Art: couldn't save a thumbnail: %s", exc)
    return data


def remote(url: str) -> bytes | None:
    """A Spotify / SoundCloud cover by its address (other sites are refused)."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not any(host == d or host.endswith("." + d) for d in REMOTE_HOSTS):
        raise ValueError("Not a Spotify or SoundCloud picture")

    def fetch():
        # SoundCloud: the 300px version is plenty for a thumbnail
        r = requests.get(url.replace("-t500x500.", "-t300x300."), timeout=10)
        if r.status_code in (403, 404, 410):
            raise NoArt()
        r.raise_for_status()
        return r.content
    return get("url:" + url, fetch)


def local(music, rel: str) -> bytes | None:
    """The cover of a file in the Music folder (its embedded art, or cover.jpg beside it)."""
    path = music.resolve(rel)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None

    def fetch():
        try:
            art = music.art(rel)
        except OSError:
            art = None
        if not art:
            raise NoArt()
        data, mime = art
        return data.read_bytes() if mime is None else data
    return get(f"file:{rel}:{mtime}", fetch)
