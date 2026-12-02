"""Weather from Open-Meteo (free, no API key). Cached for `weather_refresh_minutes`."""
import logging
import threading
import time
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

# WMO weather interpretation codes -> (label, icon name)
WMO = {
    0: ("Clear", "clear"),
    1: ("Mostly clear", "mostly-clear"),
    2: ("Partly cloudy", "partly-cloudy"),
    3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"),
    48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Drizzle", "drizzle"),
    55: ("Heavy drizzle", "drizzle"),
    56: ("Freezing drizzle", "sleet"),
    57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"),
    67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Light showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "thunder"),
    96: ("Thunderstorm, hail", "thunder"),
    99: ("Thunderstorm, hail", "thunder"),
}

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}

HEADERS = {"User-Agent": "pi-home-display/1.0"}


def describe(code):
    return WMO.get(code, ("Unknown", "cloudy"))


def _round(v):
    return None if v is None else int(round(v))


class WeatherService:
    def __init__(self, cfg: dict):
        self.location = cfg.get("location") or {}
        self.imperial = str(cfg.get("units", "imperial")).lower() != "metric"
        self.ttl = max(1, float(cfg.get("weather_refresh_minutes", 10))) * 60
        self._lock = threading.Lock()
        self._data = None
        self._fetched = 0.0
        self._coords = None

    # ---- location -------------------------------------------------------
    def _resolve_location(self):
        if self._coords:
            return self._coords
        lat = self.location.get("latitude")
        lon = self.location.get("longitude")
        name = (self.location.get("name") or "").strip()
        if lat is not None and lon is not None:
            self._coords = (float(lat), float(lon), name or f"{float(lat):.2f}, {float(lon):.2f}")
            return self._coords
        if not name:
            raise ValueError("Set location.name (or latitude/longitude) in config.json")

        parts = [p.strip() for p in name.split(",") if p.strip()]
        r = requests.get(
            GEOCODE_URL,
            params={"name": parts[0], "count": 20, "language": "en", "format": "json"},
            headers=HEADERS,
            timeout=15,
        )
        r.raise_for_status()
        results = r.json().get("results") or []
        if not results:
            raise ValueError(f"Could not find location '{name}'. Try latitude/longitude in config.json.")

        best = results[0]
        if len(parts) > 1:
            hints = []
            for p in parts[1:]:
                hints.append(p.lower())
                if p.upper() in US_STATES:
                    hints.append(US_STATES[p.upper()].lower())
            for res in results:
                fields = {str(res.get(k, "")).lower() for k in ("admin1", "admin2", "country", "country_code")}
                if any(h in fields for h in hints):
                    best = res
                    break

        region = best.get("admin1") or best.get("country") or ""
        label = f"{best['name']}, {region}" if region else best["name"]
        self._coords = (best["latitude"], best["longitude"], label)
        log.info("Resolved location '%s' -> %s (%s, %s)", name, label, best["latitude"], best["longitude"])
        return self._coords

    # ---- fetch ----------------------------------------------------------
    def get(self) -> dict:
        with self._lock:
            if self._data and time.time() - self._fetched < self.ttl:
                return self._data
            try:
                self._data = self._fetch()
                self._fetched = time.time()
            except Exception as exc:  # noqa: BLE001
                log.warning("Weather fetch failed: %s", exc)
                if self._data:
                    # Serve stale data, retry again in a minute.
                    self._fetched = time.time() - self.ttl + 60
                    return {**self._data, "stale": True, "error": str(exc)}
                raise
            return self._data

    def _fetch(self) -> dict:
        lat, lon, label = self._resolve_location()
        params = {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
            "weather_code,wind_speed_10m,is_day",
            "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max,sunrise,sunset",
            "timezone": "auto",
            "forecast_days": 8,
        }
        if self.imperial:
            params.update(temperature_unit="fahrenheit", wind_speed_unit="mph", precipitation_unit="inch")

        r = requests.get(FORECAST_URL, params=params, headers=HEADERS, timeout=20)
        r.raise_for_status()
        j = r.json()

        cur = j["current"]
        label_cur, icon_cur = describe(cur.get("weather_code"))
        current = {
            "time": cur["time"],
            "temp": _round(cur.get("temperature_2m")),
            "feels_like": _round(cur.get("apparent_temperature")),
            "humidity": _round(cur.get("relative_humidity_2m")),
            "wind": _round(cur.get("wind_speed_10m")),
            "code": cur.get("weather_code"),
            "label": label_cur,
            "icon": icon_cur,
            "is_day": bool(cur.get("is_day", 1)),
        }

        # Hourly: the current hour plus the next 24 hours.
        h = j["hourly"]
        now_hour = cur["time"][:13]
        hourly = []
        for i, t in enumerate(h["time"]):
            if t[:13] < now_hour:
                continue
            if len(hourly) >= 25:
                break
            lbl, icon = describe(h["weather_code"][i])
            hourly.append({
                "time": t,
                "temp": _round(h["temperature_2m"][i]),
                "precip": h["precipitation_probability"][i] or 0,
                "label": lbl,
                "icon": icon,
                "is_day": bool(h["is_day"][i]),
            })

        d = j["daily"]
        daily = []
        for i, day in enumerate(d["time"][:7]):
            lbl, icon = describe(d["weather_code"][i])
            daily.append({
                "date": day,
                "high": _round(d["temperature_2m_max"][i]),
                "low": _round(d["temperature_2m_min"][i]),
                "precip": d["precipitation_probability_max"][i] or 0,
                "label": lbl,
                "icon": icon,
                "sunrise": d["sunrise"][i],
                "sunset": d["sunset"][i],
            })

        return {
            "location": label,
            "units": {"temp": "°F" if self.imperial else "°C", "wind": "mph" if self.imperial else "km/h"},
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "current": current,
            "today": daily[0] if daily else None,
            "hourly": hourly,
            "daily": daily,
            "stale": False,
        }
