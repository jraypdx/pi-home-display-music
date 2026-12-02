"""Google Calendar via its secret iCal (ICS) address.

Google's ICS feed contains a calendar's *entire* history (often many MB), is slow
to generate, and is slow to parse on a Pi. So:
  * downloads use a long timeout + retries
  * old one-off events are stripped from the raw text before parsing
  * refreshing happens in a background thread; requests are served from memory
  * the last good (slimmed) copy is saved to .cache/ and used after a reboot or
    when Google is unreachable

Events are classified as:
  * "appointment" - has a start/end time
  * "all_day"     - all-day (or multi-day) events
Each kind gets its own color (event_colors in config.json); a calendar's own
"color" overrides both so you can tell calendars apart instead.
"""
import hashlib
import logging
import re
import threading
import time
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests
from requests.adapters import HTTPAdapter
from tzlocal import get_localzone
from urllib3.util.retry import Retry

from .config import ROOT

log = logging.getLogger(__name__)

WINDOW_DAYS = 7
KEEP_PAST_DAYS = 90          # one-off events that ended before this are dropped before parsing
TIMEOUT = (15, 180)          # (connect, read) seconds - Google can take a long time on big calendars
CACHE_DIR = ROOT / ".cache"
HEADERS = {"User-Agent": "pi-home-display/1.0"}


def _is_url(url) -> bool:
    return isinstance(url, str) and url.strip().lower().startswith(("http://", "https://", "webcal://"))


_VEVENT = re.compile(r"BEGIN:VEVENT\r?\n.*?END:VEVENT(?:\r?\n)?", re.S)
_RECURRING = re.compile(r"^(?:RRULE|RDATE)[;:]", re.M)
_DATES = {p: re.compile(rf"^{p}[^\r\n]*:(\d{{8}})", re.M) for p in ("DTSTART", "DTEND", "RECURRENCE-ID")}


def slim_ics(raw: bytes, cutoff: str) -> bytes:
    """Drop non-recurring VEVENTs whose dates are all before `cutoff` (YYYYMMDD)."""
    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold long lines so each property is on one line

    def keep(block: str) -> bool:
        if _RECURRING.search(block):
            return True
        found = False
        for rx in _DATES.values():
            m = rx.search(block)
            if m:
                found = True
                if m.group(1) >= cutoff:
                    return True
        return not found  # keep anything we couldn't date

    out, pos = [], 0
    for m in _VEVENT.finditer(text):
        out.append(text[pos:m.start()])
        if keep(m.group(0)):
            out.append(m.group(0))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out).encode("utf-8")


def _friendly(exc: Exception) -> str:
    if isinstance(exc, requests.exceptions.Timeout) or "timed out" in str(exc).lower():
        return "Google took too long to respond"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "no connection to Google"
    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
        return f"Google returned HTTP {exc.response.status_code}"
    return str(exc)


class CalendarService:
    def __init__(self, cfg: dict):
        tz_name = cfg.get("timezone")
        self.tz = ZoneInfo(tz_name) if tz_name else get_localzone()
        self.ttl = max(1, float(cfg.get("calendar_refresh_minutes", 5))) * 60
        colors = cfg.get("event_colors") or {}
        self.color_appt = colors.get("appointment") or "#0894D4"
        self.color_all_day = colors.get("all_day") or "#F5A524"
        self.calendars = [c for c in cfg.get("calendars") or [] if _is_url(c.get("ics_url"))]

        self._http = requests.Session()
        retry = Retry(total=3, connect=3, read=2, backoff_factor=5,
                      status_forcelist=(429, 500, 502, 503, 504), allowed_methods=("GET",))
        self._http.mount("https://", HTTPAdapter(max_retries=retry))
        self._http.mount("http://", HTTPAdapter(max_retries=retry))

        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._data = None
        self._next_refresh = 0.0
        self._refreshing = False
        self._last_good = {}  # url -> parsed icalendar.Calendar
        self._kick()          # start loading right away

    # ---- public ---------------------------------------------------------
    def get(self) -> dict:
        self._kick()
        if self._data is None:
            self._ready.wait(timeout=5)
        data = self._data
        if data is None:
            return {"loading": True, "days": [], "events": [], "demo": False, "errors": []}
        return data

    # ---- background refresh ---------------------------------------------
    def _kick(self):
        with self._lock:
            if self._refreshing or time.time() < self._next_refresh:
                return
            self._refreshing = True
        threading.Thread(target=self._refresh, name="calendar-refresh", daemon=True).start()

    def _refresh(self):
        data = None
        try:
            t0 = time.time()
            data = self._build()
            log.info("Calendar refreshed in %.1fs (%d events this week)", time.time() - t0, len(data["events"]))
        except Exception:  # noqa: BLE001
            log.exception("Calendar refresh failed")
        with self._lock:
            if data is not None:
                self._data = data
            failed = data is None or bool(data["errors"])
            self._next_refresh = time.time() + (60 if failed else self.ttl)
            self._refreshing = False
        self._ready.set()

    # ---- building -------------------------------------------------------
    def _build(self) -> dict:
        now = datetime.now(self.tz)
        start = datetime.combine(now.date(), dtime.min, tzinfo=self.tz)
        end = start + timedelta(days=WINDOW_DAYS)
        day_keys = [(start.date() + timedelta(days=i)).isoformat() for i in range(WINDOW_DAYS)]
        cutoff = (now.date() - timedelta(days=KEEP_PAST_DAYS)).strftime("%Y%m%d")

        events, errors = [], []
        demo = not self.calendars
        if demo:
            events = self._demo_events(start, day_keys)
        else:
            for idx, cal in enumerate(self.calendars):
                name = cal.get("name") or f"Calendar {idx + 1}"
                url = cal["ics_url"].strip()
                ical = None
                try:
                    slim = slim_ics(self._download(url), cutoff)
                    ical = icalendar.Calendar.from_ical(slim)
                    self._last_good[url] = ical
                    self._save_cache(url, slim)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Calendar '%s' download failed: %s", name, exc)
                    ical = self._last_good.get(url) or self._load_cache(url)
                    note = "showing saved copy" if ical is not None else "no saved copy yet"
                    errors.append(f"{name}: {_friendly(exc)} ({note})")
                if ical is not None:
                    try:
                        events.extend(self._expand(ical, idx, name, cal.get("color"), start, end, day_keys))
                    except Exception as exc:  # noqa: BLE001
                        log.exception("Calendar '%s' could not be parsed", name)
                        errors.append(f"{name}: {exc}")

        events.sort(key=lambda e: (e["days"][0], 0 if e["all_day"] else 1, e.pop("_sort"), e["title"].lower()))
        return {
            "generated_at": now.isoformat(),
            "timezone": str(self.tz),
            "days": day_keys,
            "events": events,
            "demo": demo,
            "errors": errors,
        }

    def _download(self, url: str) -> bytes:
        if url.lower().startswith("webcal://"):
            url = "https://" + url[len("webcal://"):]
        r = self._http.get(url, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.content

    # ---- disk cache -----------------------------------------------------
    @staticmethod
    def _cache_file(url: str):
        return CACHE_DIR / f"cal-{hashlib.sha256(url.encode()).hexdigest()[:16]}.ics"

    def _save_cache(self, url: str, data: bytes):
        try:
            CACHE_DIR.mkdir(exist_ok=True)
            tmp = self._cache_file(url).with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(self._cache_file(url))
        except OSError as exc:
            log.warning("Could not save calendar cache: %s", exc)

    def _load_cache(self, url: str):
        path = self._cache_file(url)
        if not path.exists():
            return None
        try:
            ical = icalendar.Calendar.from_ical(path.read_bytes())
            self._last_good[url] = ical
            log.info("Using saved calendar copy from %s", time.ctime(path.stat().st_mtime))
            return ical
        except Exception as exc:  # noqa: BLE001
            log.warning("Saved calendar copy unreadable: %s", exc)
            return None

    # ---- expansion ------------------------------------------------------
    def _expand(self, ical, idx, cal_name, cal_color, start, end, day_keys):
        out = []
        valid_days = set(day_keys)
        for comp in recurring_ical_events.of(ical).between(start, end):
            if str(comp.get("STATUS", "")).upper() == "CANCELLED":
                continue
            dtstart = comp.get("DTSTART")
            if dtstart is None:
                continue
            s = dtstart.dt
            all_day = not isinstance(s, datetime)

            if comp.get("DTEND") is not None:
                e = comp.get("DTEND").dt
            elif comp.get("DURATION") is not None:
                e = s + comp.get("DURATION").dt
            else:
                e = s + timedelta(days=1) if all_day else s

            if all_day:
                if isinstance(e, datetime):
                    e = e.date()
                if e <= s:
                    e = s + timedelta(days=1)
                days = [(s + timedelta(days=i)).isoformat() for i in range((e - s).days)]
            else:
                if not isinstance(e, datetime):
                    e = datetime.combine(e, dtime.min)
                s = s.replace(tzinfo=self.tz) if s.tzinfo is None else s.astimezone(self.tz)
                e = e.replace(tzinfo=self.tz) if e.tzinfo is None else e.astimezone(self.tz)
                last = (e - timedelta(microseconds=1)).date() if e > s else s.date()
                days = [(s.date() + timedelta(days=i)).isoformat() for i in range((last - s.date()).days + 1)]

            days = [d for d in days if d in valid_days]
            if not days:
                continue
            out.append(self._make(
                uid=f"{idx}-{comp.get('UID', '')}-{s.isoformat()}",
                title=str(comp.get("SUMMARY") or "(No title)"),
                start=s, end=e, all_day=all_day,
                location=str(comp.get("LOCATION") or ""),
                cal_name=cal_name, cal_color=cal_color, days=days,
            ))
        return out

    def _make(self, uid, title, start, end, all_day, location, cal_name, cal_color, days):
        kind = "all_day" if all_day else "appointment"
        color = cal_color or (self.color_all_day if all_day else self.color_appt)
        return {
            "id": uid,
            # Events with "@" in the title are listed under "Coming up this week".
            # A leading "@" (e.g. "@Dentist") is only a marker, so it is hidden.
            "title": title.lstrip("@").strip() or title,
            "flagged": "@" in title,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "all_day": all_day,
            "kind": kind,
            "location": location,
            "calendar": cal_name,
            "color": color,
            "days": days,
            "_sort": 0 if all_day else start.timestamp(),
        }

    # ---------------------------------------------------------------------
    def _demo_events(self, start, day_keys):
        """Sample events so the layout can be previewed before a calendar is configured."""
        def at(day, hour, minute=0):
            return start + timedelta(days=day, hours=hour, minutes=minute)

        def d(day):
            return start.date() + timedelta(days=day)

        timed = [
            (0, 9, 0, 30, "Team stand-up", ""),
            (0, 14, 0, 60, "Dentist appointment", "Bright Smile Dental"),
            (0, 18, 30, 90, "Dinner with Sam", "Luigi's"),
            (1, 17, 0, 90, "Soccer practice", "Westside Park"),
            (2, 10, 0, 120, "@Car service", "Main St Auto"),
            (2, 19, 0, 60, "Book club", ""),
            (5, 12, 0, 60, "Lunch with Alex", ""),
        ]
        all_day = [
            (1, 1, "Recycling pickup"),
            (3, 2, "Weekend trip"),
            (6, 1, "@Mom's birthday"),
        ]
        valid = set(day_keys)
        out = []
        for i, (day, h, m, mins, title, loc) in enumerate(timed):
            s = at(day, h, m)
            out.append(self._make(f"demo-t{i}", title, s, s + timedelta(minutes=mins), False, loc,
                                  "Sample", None, [s.date().isoformat()]))
        for i, (day, length, title) in enumerate(all_day):
            days = [k for k in ((d(day) + timedelta(days=n)).isoformat() for n in range(length)) if k in valid]
            out.append(self._make(f"demo-a{i}", title, d(day), d(day + length), True, "",
                                  "Sample", None, days))
        return out
