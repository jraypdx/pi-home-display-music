"""Music library: browses the Music folder, reads tags/cover art, and serves audio
in a format Chromium can play (AIFF is converted to WAV; other unsupported files
are converted with ffmpeg if it is installed)."""
import array
import hashlib
import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import ROOT

try:
    import mutagen
except ImportError:  # tags/art are optional; filenames are used instead
    mutagen = None

log = logging.getLogger(__name__)

# Played directly by Chromium.
NATIVE = {".mp3", ".wav", ".flac", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".webm"}
# Converted on the server before playing.
AIFF = {".aiff", ".aif", ".aifc"}
FFMPEG_ONLY = {".wma", ".ape", ".wv", ".alac"}
AUDIO_EXTS = NATIVE | AIFF | FFMPEG_ONLY

CACHE_DIR = ROOT / ".cache" / "music"
TAGS_FILE = ROOT / ".cache" / "music-tags.json"
MAX_CONVERTED = 6  # converted files kept on disk
COVER_NAMES = ("cover", "folder", "front", "album", "albumart")


def default_music_folder() -> Path:
    if sys.platform == "win32":
        # The Music folder may be moved (e.g. to OneDrive); ask Windows where it is.
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
            value, _ = winreg.QueryValueEx(key, "My Music")
            path = Path(os.path.expandvars(value))
            if path.is_dir():
                return path
        except OSError:
            pass
    else:
        try:
            out = subprocess.run(["xdg-user-dir", "MUSIC"], capture_output=True, text=True, timeout=5).stdout.strip()
            if out and Path(out).is_dir() and Path(out) != Path.home():
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path.home() / "Music"


class MusicLibrary:
    def __init__(self, cfg: dict):
        folder = cfg.get("music_folder")
        self.root = Path(os.path.expanduser(folder)) if folder else default_music_folder()
        self._lock = threading.Lock()
        self._tree = None  # {rel_dir: (subdirs, files)}
        self._tree_at = 0.0
        self._tags = self._load_tags()
        self._tags_dirty = False
        self._bg_busy = False
        self._convert_locks: dict[str, threading.Lock] = {}

    # ---------- paths ----------
    def resolve(self, rel: str) -> Path:
        """Turn a library-relative path into an absolute one, refusing anything outside the Music folder."""
        path = (self.root / (rel or "")).resolve()
        root = self.root.resolve()
        if path != root and root not in path.parents:
            raise FileNotFoundError(rel)
        return path

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    # ---------- folder tree ----------
    def _scan(self) -> dict:
        tree = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted((d for d in dirnames if not d.startswith(".")), key=str.lower)
            rel = Path(dirpath).relative_to(self.root).as_posix()
            rel = "" if rel == "." else rel
            files = sorted((f for f in filenames if Path(f).suffix.lower() in AUDIO_EXTS and not f.startswith("._")),
                           key=str.lower)
            tree[rel] = (dirnames[:], files)
        return tree

    def tree(self) -> dict:
        with self._lock:
            if self._tree is None or time.time() - self._tree_at > 120:
                self._tree = self._scan() if self.root.is_dir() else {"": ([], [])}
                self._tree_at = time.time()
            return self._tree

    def _count(self, tree: dict, rel: str) -> int:
        subdirs, files = tree.get(rel, ([], []))
        return len(files) + sum(self._count(tree, f"{rel}/{d}" if rel else d) for d in subdirs)

    def _all_files(self, tree: dict, rel: str) -> list[str]:
        subdirs, files = tree.get(rel, ([], []))
        out = [f"{rel}/{f}" if rel else f for f in files]
        for d in subdirs:
            out += self._all_files(tree, f"{rel}/{d}" if rel else d)
        return out

    def browse(self, rel: str = "") -> dict:
        if not self.root.is_dir():
            return {"root": str(self.root), "missing": True, "path": "", "folders": [], "tracks": []}
        self.resolve(rel)
        tree = self.tree()
        if rel not in tree:
            raise FileNotFoundError(rel)
        subdirs, files = tree[rel]
        folders = []
        for d in subdirs:
            sub = f"{rel}/{d}" if rel else d
            n = self._count(tree, sub)
            if n:
                folders.append({"name": d, "path": sub, "count": n})
        # Reading tags is slow on an SD card: spend at most ~2s, use file names for the rest
        # and finish reading them in the background (the page asks again when "partial").
        paths = [f"{rel}/{f}" if rel else f for f in files]
        deadline = time.monotonic() + 2
        tracks, pending = [], []
        for p in paths:
            if time.monotonic() < deadline or self.is_cached(p):
                tracks.append(self.info(p))
            else:
                tracks.append({"path": p, "title": Path(p).stem, "artist": "", "album": "", "duration": None, "track": None})
                pending.append(p)
        if pending:
            self._read_in_background(pending)
        else:
            self._save_tags()
        return {"root": str(self.root), "name": rel.rsplit("/", 1)[-1] if rel else self.root.name,
                "path": rel, "folders": folders, "tracks": tracks, "partial": bool(pending)}

    def is_cached(self, rel: str) -> bool:
        cached = self._tags.get(rel)
        if not cached:
            return False
        try:
            st = self.resolve(rel).stat()
        except OSError:
            return False
        return cached.get("stamp") == f"{st.st_mtime_ns}:{st.st_size}"

    def _read_in_background(self, paths: list[str]):
        with self._lock:
            if self._bg_busy:
                return
            self._bg_busy = True

        def work():
            try:
                for p in paths:
                    try:
                        self.info(p)
                    except OSError:
                        pass
                self._save_tags()
            finally:
                self._bg_busy = False
        threading.Thread(target=work, daemon=True).start()

    def all_tracks(self, rel: str = "") -> list[dict]:
        """Every track under a folder (for Play all / Shuffle). Titles come from file names to stay fast."""
        self.resolve(rel)
        return [{"path": p, "title": Path(p).stem, "artist": "", "album": ""} for p in self._all_files(self.tree(), rel)]

    # ---------- tags ----------
    def _load_tags(self) -> dict:
        try:
            return json.loads(TAGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_tags(self):
        if not self._tags_dirty:
            return
        try:
            TAGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = TAGS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._tags), encoding="utf-8")
            os.replace(tmp, TAGS_FILE)
            self._tags_dirty = False
        except OSError as exc:
            log.warning("Could not save music tag cache: %s", exc)

    def info(self, rel: str) -> dict:
        path = self.resolve(rel)
        st = path.stat()
        stamp = f"{st.st_mtime_ns}:{st.st_size}"
        cached = self._tags.get(rel)
        if not cached or cached.get("stamp") != stamp:
            cached = {"stamp": stamp, **read_tags(path)}
            self._tags[rel] = cached
            self._tags_dirty = True
        return {"path": rel, "title": cached.get("title") or path.stem, "artist": cached.get("artist", ""),
                "album": cached.get("album", ""), "duration": cached.get("duration"),
                "track": cached.get("track")}

    def track_info(self, rel: str) -> dict:
        out = self.info(rel)
        self._save_tags()
        return out

    # ---------- cover art ----------
    def art(self, rel: str):
        """Returns (bytes, mimetype) or (Path, None) or None."""
        path = self.resolve(rel)
        data = read_art(path)
        if data:
            return data
        for f in sorted(path.parent.iterdir()):
            if f.suffix.lower() in (".jpg", ".jpeg", ".png") and f.stem.lower() in COVER_NAMES:
                return f, None
        return None

    # ---------- playable audio ----------
    def playable(self, rel: str, force_convert: bool = False) -> Path:
        path = self.resolve(rel)
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
            raise FileNotFoundError(rel)
        ext = path.suffix.lower()
        if ext in NATIVE and not force_convert:
            return path

        use_ffmpeg = force_convert or ext in FFMPEG_ONLY
        st = path.stat()
        digest = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:16]
        out = CACHE_DIR / (digest + (".flac" if use_ffmpeg else ".wav"))
        with self._lock:
            lock = self._convert_locks.setdefault(digest, threading.Lock())
        with lock:
            if out.exists():
                os.utime(out)
                return out
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(out.suffix + ".part")
            started = time.monotonic()
            log.info("Converting %s (%s) before playing it...", path.name, "ffmpeg" if use_ffmpeg else "AIFF to WAV")
            if use_ffmpeg:
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    raise UnsupportedAudio(f"{path.name}: install ffmpeg to play {ext} files")
                proc = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(path), "-vn", "-f", "flac", str(tmp)],
                                      capture_output=True, text=True)
                if proc.returncode:
                    tmp.unlink(missing_ok=True)
                    raise UnsupportedAudio(f"{path.name}: {proc.stderr.strip()[:200]}")
            else:
                try:
                    aiff_to_wav(path, tmp)
                except Exception as exc:  # noqa: BLE001
                    tmp.unlink(missing_ok=True)
                    raise UnsupportedAudio(f"{path.name}: {exc}") from exc
            os.replace(tmp, out)
            log.info("Converted %s in %.1fs", path.name, time.monotonic() - started)
            self._prune_cache(keep=out)
            return out

    def _prune_cache(self, keep: Path):
        files = sorted((f for f in CACHE_DIR.iterdir() if f.suffix in (".wav", ".flac")),
                       key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[MAX_CONVERTED:]:
            if f != keep:
                try:
                    f.unlink()
                except OSError:
                    pass


class UnsupportedAudio(Exception):
    pass


# ---------------- tag reading ----------------
def _first(v):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    if hasattr(v, "text"):  # ID3 frame
        v = v.text[0] if v.text else ""
    return str(v).strip()


def read_tags(path: Path) -> dict:
    out = {}
    if mutagen is None:
        return out
    try:
        f = mutagen.File(path)
    except Exception:  # noqa: BLE001
        return out
    if f is None:
        return out
    if getattr(f, "info", None) and getattr(f.info, "length", None):
        out["duration"] = round(f.info.length, 1)
    tags = f.tags
    if not tags:
        return out
    keys = {
        "title": ("TIT2", "\xa9nam", "title", "Title"),
        "artist": ("TPE1", "\xa9ART", "artist", "Artist", "TPE2", "aART", "albumartist"),
        "album": ("TALB", "\xa9alb", "album", "Album"),
        "track": ("TRCK", "trkn", "tracknumber", "Track"),
    }
    for name, candidates in keys.items():
        for k in candidates:
            try:
                v = tags.get(k)
            except Exception:  # noqa: BLE001
                v = None
            if v:
                if name == "track":
                    v = v[0][0] if k == "trkn" else _first(v).split("/")[0]
                    try:
                        out[name] = int(v)
                    except (TypeError, ValueError):
                        pass
                else:
                    out[name] = _first(v)
                break
    return out


def read_art(path: Path):
    if mutagen is None:
        return None
    try:
        f = mutagen.File(path)
    except Exception:  # noqa: BLE001
        return None
    if f is None:
        return None
    pics = getattr(f, "pictures", None)  # FLAC
    if pics:
        return pics[0].data, pics[0].mime or "image/jpeg"
    tags = f.tags
    if not tags:
        return None
    if hasattr(tags, "getall"):  # ID3 (mp3, aiff, wav)
        apic = tags.getall("APIC")
        if apic:
            return apic[0].data, apic[0].mime or "image/jpeg"
    covr = tags.get("covr") if hasattr(tags, "get") else None  # MP4
    if covr:
        img = covr[0]
        return bytes(img), "image/png" if getattr(img, "imageformat", 0) == 14 else "image/jpeg"
    return None


# ---------------- AIFF -> WAV (pure Python; Chromium can't play AIFF) ----------------
def _ieee_extended(b: bytes) -> float:
    exp = ((b[0] & 0x7F) << 8) | b[1]
    mant = int.from_bytes(b[2:10], "big")
    if exp == 0 and mant == 0:
        return 0.0
    return mant * 2.0 ** (exp - 16383 - 63)


def aiff_to_wav(src: Path, dst: Path):
    with open(src, "rb") as f:
        form, _, kind = struct.unpack(">4sI4s", f.read(12))
        if form != b"FORM" or kind not in (b"AIFF", b"AIFC"):
            raise ValueError("not an AIFF file")
        comm = ssnd = None
        while True:
            head = f.read(8)
            if len(head) < 8:
                break
            cid, size = struct.unpack(">4sI", head)
            if cid == b"COMM":
                comm = f.read(size)
            elif cid == b"SSND":
                offset, _ = struct.unpack(">II", f.read(8))
                ssnd = (f.tell() + offset, size - 8 - offset)
                f.seek(size - 8, 1)
            else:
                f.seek(size, 1)
            if size % 2:
                f.seek(1, 1)
        if not comm or not ssnd:
            raise ValueError("missing COMM/SSND chunk")

        channels, frames, bits = struct.unpack(">hIh", comm[:8])
        rate = _ieee_extended(comm[8:18])
        comp = comm[18:22] if kind == b"AIFC" and len(comm) >= 22 else b"NONE"
        width = (bits + 7) // 8
        fmt_tag, little = 1, False
        if comp in (b"NONE", b"twos"):
            pass
        elif comp == b"sowt":
            little = True
        elif comp in (b"fl32", b"FL32"):
            fmt_tag, width, bits = 3, 4, 32
        elif comp in (b"fl64", b"FL64"):
            fmt_tag, width, bits = 3, 8, 64
        else:
            raise ValueError(f"compressed AIFF ({comp.decode(errors='replace')}) is not supported")
        data_len = min(frames * channels * width, ssnd[1])
        data_len -= data_len % (channels * width)
        block = channels * width

        with open(dst, "wb") as out:
            out.write(struct.pack("<4sI4s", b"RIFF", 36 + data_len + (data_len % 2), b"WAVE"))
            out.write(struct.pack("<4sIHHIIHH", b"fmt ", 16, fmt_tag, channels, int(round(rate)),
                                  int(round(rate)) * block, block, width * 8))
            out.write(struct.pack("<4sI", b"data", data_len))
            f.seek(ssnd[0])
            remaining = data_len
            chunk = 786432  # divisible by 1, 2, 3, 4 and 8
            while remaining > 0:
                buf = f.read(min(chunk, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                out.write(_to_little_endian(buf, width, fmt_tag, little))
            if remaining > 0:
                out.write(b"\0" * remaining)
            if data_len % 2:
                out.write(b"\0")


def _to_little_endian(buf: bytes, width: int, fmt_tag: int, little: bool) -> bytes:
    if width == 1:  # AIFF 8-bit is signed, WAV 8-bit is unsigned
        return buf.translate(_SIGNED_TO_UNSIGNED)
    if little:
        return buf
    if width == 3:
        out = bytearray(len(buf))
        out[0::3], out[1::3], out[2::3] = buf[2::3], buf[1::3], buf[0::3]
        return bytes(out)
    arr = array.array({2: "h", 4: "i", 8: "q"}[width])
    arr.frombytes(buf)
    arr.byteswap()  # big-endian bytes -> little-endian bytes
    return arr.tobytes()


_SIGNED_TO_UNSIGNED = bytes((b + 128) & 0xFF for b in range(256))
