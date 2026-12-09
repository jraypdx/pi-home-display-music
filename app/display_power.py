"""Turns the screen off and on at set times (config.json -> "display_schedule").

Works on the Raspberry Pi. It tries every method available:
  - vcgencmd display_power   (firmware / "fkms" graphics driver: cuts the HDMI signal)
  - xset dpms                (X11 desktop)
  - wlr-randr                (Wayland desktop: labwc / wayfire)
While the screen is off, touching it wakes it for a few minutes ("wake_minutes").
On other systems (e.g. Windows while developing) it only logs what it would do.
"""
import datetime as dt
import glob
import logging
import os
import shutil
import subprocess
import sys
import select
import threading
import time
from zoneinfo import ZoneInfo

from tzlocal import get_localzone

log = logging.getLogger(__name__)


def parse_hhmm(value: str) -> dt.time:
    h, m = str(value).strip().split(":")
    return dt.time(int(h) % 24, int(m))


def screen_should_be_on(now: dt.time, off: dt.time, on: dt.time) -> bool:
    if off == on:
        return True
    if off < on:  # e.g. off 00:00, on 06:00 -> dark from midnight to 6
        return not (off <= now < on)
    return on <= now < off  # e.g. off 23:00, on 07:00 -> lit from 7 to 23


def _run(cmd: list[str], env=None) -> bool:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("%s failed: %s", cmd[0], exc)
        return False
    if proc.returncode:
        log.debug("%s failed: %s", " ".join(cmd), (proc.stderr or proc.stdout).strip())
    return proc.returncode == 0


def _desktop_env() -> dict:
    """Environment for reaching the logged-in desktop (screen + sound) from the systemd service."""
    env = dict(os.environ)
    uid = os.getuid()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    bus = os.path.join(env["XDG_RUNTIME_DIR"], "bus")
    if "DBUS_SESSION_BUS_ADDRESS" not in env and os.path.exists(bus):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    env.setdefault("DISPLAY", ":0")
    xauth = os.path.expanduser("~/.Xauthority")
    if "XAUTHORITY" not in env and os.path.exists(xauth):
        env["XAUTHORITY"] = xauth
    if "WAYLAND_DISPLAY" not in env:
        sockets = sorted(glob.glob(os.path.join(env["XDG_RUNTIME_DIR"], "wayland-[0-9]")))
        if sockets:
            env["WAYLAND_DISPLAY"] = os.path.basename(sockets[0])
    return env


def set_screen(on: bool) -> bool:
    """Returns True if at least one method worked."""
    if not sys.platform.startswith("linux"):
        log.info("Display schedule: would turn the screen %s (only works on the Pi)", "on" if on else "off")
        return True
    ok = False
    env = _desktop_env()

    if shutil.which("vcgencmd"):
        ok |= _run(["vcgencmd", "display_power", "1" if on else "0"])

    if shutil.which("wlr-randr") and env.get("WAYLAND_DISPLAY"):
        try:
            listing = subprocess.run(["wlr-randr"], capture_output=True, text=True, timeout=10, env=env).stdout
            outputs = [line.split()[0] for line in listing.splitlines() if line and not line[0].isspace()]
        except (OSError, subprocess.SubprocessError):
            outputs = []
        for name in outputs:
            ok |= _run(["wlr-randr", "--output", name, "--on" if on else "--off"], env)

    if shutil.which("xset"):
        if on:
            ok |= _run(["xset", "dpms", "force", "on"], env)
            _run(["xset", "-dpms"], env)  # keep automatic blanking off during the day
            _run(["xset", "s", "reset"], env)
        else:
            _run(["xset", "+dpms"], env)
            ok |= _run(["xset", "dpms", "force", "off"], env)
    return ok


def _touch_devices() -> list[str]:
    """/dev/input/eventN paths of touchscreens (devices reporting absolute X/Y or multitouch positions)."""
    found = []
    for cap in glob.glob("/sys/class/input/event*/device/capabilities/abs"):
        try:
            words = open(cap).read().split()  # hex words, most significant first
            bits = int("".join(w.zfill(16) for w in words), 16) if words else 0
        except (OSError, ValueError):
            continue
        # ABS_X (0x00) + ABS_Y (0x01), or ABS_MT_POSITION_X (0x35)
        if (bits & 0b11) == 0b11 or bits & (1 << 0x35):
            found.append("/dev/input/" + cap.split("/")[4])
    return found


class DisplaySchedule:
    """Turns the screen off/on on schedule. While it's off, touching the screen (or wake() from the page,
    e.g. a timer going off) turns it back on for `wake_minutes` after the last touch."""

    def __init__(self, cfg: dict):
        tz_name = cfg.get("timezone")
        self.tz = ZoneInfo(tz_name) if tz_name else get_localzone()
        self._read(cfg)
        self._started = False
        self._state = None
        self._failed_logged = False
        self._awake_until = 0.0     # monotonic time; > now while woken early by a touch
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._changed = threading.Event()  # wakes the loop at once after a touch

    def _read(self, cfg: dict):
        sched = cfg.get("display_schedule") or {}
        enabled = bool(sched.get("enabled", True)) and bool(sched.get("off")) and bool(sched.get("on"))
        self.wake_seconds = max(30, float(sched.get("wake_minutes", 5)) * 60)
        if enabled:
            try:
                self.off = parse_hhmm(sched["off"])
                self.on = parse_hhmm(sched["on"])
            except (ValueError, KeyError):
                log.warning("display_schedule: times must look like \"00:00\" and \"06:00\"; schedule disabled")
                enabled = False
        self.enabled = enabled

    def _describe(self):
        if not self.enabled:
            log.info("Display schedule: disabled")
        else:
            log.info("Display schedule: screen off at %s, on at %s (a touch wakes it for %d min)",
                     self.off.strftime("%H:%M"), self.on.strftime("%H:%M"), self.wake_seconds // 60)

    def reconfigure(self, cfg: dict):
        """New display_schedule settings (from the settings pages): takes effect at once."""
        with self._lock:
            self._read(cfg)
            self._awake_until = 0.0
        if self._started:
            self._describe()
            self._changed.set()  # turns the screen back on now if it's off and no longer should be
        else:
            self.start()

    def start(self):
        self._describe()
        if not self.enabled or self._started:
            return
        self._started = True
        threading.Thread(target=self._loop, name="display-schedule", daemon=True).start()
        if sys.platform.startswith("linux"):
            threading.Thread(target=self._watch_touch, name="display-touch", daemon=True).start()

    # ----- state the page can ask about -----
    def scheduled_on(self) -> bool:
        return not self.enabled or screen_should_be_on(dt.datetime.now(self.tz).time(), self.off, self.on)

    def status(self) -> dict:
        """on: the screen is lit (or should be). woken: lit early by a touch, and will go dark again."""
        if self.scheduled_on():
            return {"on": True, "woken": False}
        woken = time.monotonic() < self._awake_until
        return {"on": woken, "woken": woken}

    def wake(self, reason: str = "touch"):
        """Turn the screen on now if it's off for the night (or keep it on while woken). No-op during the day."""
        if self.scheduled_on():
            return
        with self._lock:
            was_awake = time.monotonic() < self._awake_until
            self._awake_until = time.monotonic() + self.wake_seconds
        if not was_awake:
            log.info("Display schedule: woken early (%s)", reason)
            self._changed.set()

    # ----- loops -----
    def _loop(self):
        first = True
        while not self._stop.is_set():
            want_on = self.scheduled_on() or time.monotonic() < self._awake_until
            if first and want_on:
                self._state = True  # screen is already on after boot; nothing to do
            elif want_on != self._state:
                if set_screen(want_on):
                    log.info("Display schedule: screen turned %s", "on" if want_on else "off")
                    self._state = want_on
                    self._failed_logged = False
                elif not self._failed_logged:
                    log.warning("Display schedule: could not turn the screen %s (will keep trying)",
                                "on" if want_on else "off")
                    self._failed_logged = True
            first = False
            self._changed.wait(5)
            self._changed.clear()

    def _watch_touch(self):
        """Read the touchscreen straight from the kernel, so a touch is noticed even when the desktop has
        switched the screen output off (the browser gets no touches then). Needs the "input" group."""
        warned = False
        while not self._stop.is_set():
            fds = []
            for path in _touch_devices():
                try:
                    fds.append(os.open(path, os.O_RDONLY | os.O_NONBLOCK))
                except PermissionError:
                    if not warned:
                        log.warning("Display schedule: can't read %s, so touching the dark screen won't wake it. "
                                    "Fix: sudo usermod -aG input $USER, then reboot", path)
                        warned = True
                except OSError:
                    pass
            if not fds:
                self._stop.wait(60)  # no touchscreen (yet): look again later
                continue
            try:
                while not self._stop.is_set():
                    ready, _, _ = select.select(fds, [], [], 60)
                    for fd in ready:
                        if not os.read(fd, 4096):
                            raise OSError("device gone")
                    if ready:
                        self.wake("touch")
                        time.sleep(0.5)  # a touch is a burst of events; no need to handle each one
                        for fd in fds:  # throw away the rest of the burst
                            try:
                                while os.read(fd, 4096):
                                    pass
                            except BlockingIOError:
                                pass
            except OSError:
                self._stop.wait(5)  # unplugged: reopen
            finally:
                for fd in fds:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
