"""Core Open-Meteo weather client.

Standard-library only: ``urllib`` for HTTP, ``json`` for parsing and an
in-memory TTL cache. This module has no FastAPI (or any third-party)
dependency, so it can be unit-tested without installing anything and
without real network access -- the fetch function is injectable.

Data source: Open-Meteo public forecast API
(https://api.open-meteo.com/v1/forecast), which needs no API key.

Every result carries a ``source`` field so callers can always tell where
the numbers came from:

- ``"live"``            -- just fetched from Open-Meteo
- ``"cache"``           -- served from the in-memory TTL cache
- ``"fallback-sample"`` -- the live fetch failed; clearly-labelled SAMPLE
                           data, *not* a real reading for the location
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Callable, Dict, List, Optional

BASE_URL = "https://api.open-meteo.com/v1/forecast"

# Current-weather fields requested from Open-Meteo.
CURRENT_FIELDS = "temperature_2m,wind_speed_10m,weather_code"

DEFAULT_TTL_SECONDS = 600  # 10 minutes
DEFAULT_TIMEOUT_SECONDS = 10

# A fetch function takes a URL and returns the decoded JSON payload as a
# dict. Tests inject a fake; production uses ``default_fetch`` below.
FetchFn = Callable[[str], dict]
ClockFn = Callable[[], float]

# Clearly-labelled sample data, returned ONLY when the live fetch fails.
# These are illustrative placeholder values, not a reading for any place.
FALLBACK_SAMPLE: Dict[str, object] = {
    "temperature_c": 30.0,
    "wind_speed_kmh": 12.0,
    "weather_code": 0,
    "weather_description": "Clear sky (sample)",
    "time": None,
}

FALLBACK_NOTE = (
    "Live weather fetch failed; this is SAMPLE fallback data for "
    "demonstration only, not a real reading for the requested location."
)

# Preset cities for GET /weather/cities. Coordinates are city centres.
PRESET_CITIES: List[Dict[str, object]] = [
    {"city": "Dubai", "country": "United Arab Emirates", "lat": 25.2048, "lon": 55.2708},
    {"city": "Abu Dhabi", "country": "United Arab Emirates", "lat": 24.4539, "lon": 54.3773},
    {"city": "London", "country": "United Kingdom", "lat": 51.5074, "lon": -0.1278},
    {"city": "Mumbai", "country": "India", "lat": 19.0760, "lon": 72.8777},
    {"city": "New York", "country": "United States", "lat": 40.7128, "lon": -74.0060},
]

# Subset of WMO weather codes used by Open-Meteo.
WEATHER_CODE_DESCRIPTIONS: Dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def describe_weather_code(code: Optional[int]) -> str:
    """Human-readable label for a WMO weather code (best effort)."""
    if code is None:
        return "Unknown"
    return WEATHER_CODE_DESCRIPTIONS.get(int(code), "Unknown")


def validate_coordinates(lat: float, lon: float) -> None:
    """Raise ``ValueError`` for coordinates outside valid ranges."""
    if not -90.0 <= float(lat) <= 90.0:
        raise ValueError(f"lat must be between -90 and 90, got {lat!r}")
    if not -180.0 <= float(lon) <= 180.0:
        raise ValueError(f"lon must be between -180 and 180, got {lon!r}")


def build_url(lat: float, lon: float) -> str:
    """Build the Open-Meteo forecast URL for current weather at lat/lon."""
    validate_coordinates(lat, lon)
    query = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": CURRENT_FIELDS,
            "timezone": "auto",
        }
    )
    return f"{BASE_URL}?{query}"


def default_fetch(url: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """Fetch ``url`` with stdlib urllib and return the decoded JSON dict.

    Raises on network/HTTP/JSON errors; ``WeatherClient`` turns those
    into labelled fallback-sample data.
    """
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "live-weather-dashboard-api/0.1"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8")
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("Open-Meteo response was not a JSON object")
    return payload


def parse_response(payload: dict, lat: float, lon: float) -> Dict[str, object]:
    """Parse an Open-Meteo payload into this project's weather dict.

    ``source`` is left for the caller (live/cache) to set; parsing itself
    only extracts the reading. Raises ``ValueError`` if the expected
    ``current`` block or its fields are missing.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    current = payload.get("current")
    if not isinstance(current, dict):
        raise ValueError("payload is missing the 'current' object")
    try:
        temperature = current["temperature_2m"]
        wind_speed = current["wind_speed_10m"]
        weather_code = current["weather_code"]
    except KeyError as exc:
        raise ValueError(f"payload 'current' is missing field {exc}") from exc

    code = int(weather_code) if weather_code is not None else None
    return {
        "lat": float(payload.get("latitude", lat)),
        "lon": float(payload.get("longitude", lon)),
        "temperature_c": float(temperature) if temperature is not None else None,
        "wind_speed_kmh": float(wind_speed) if wind_speed is not None else None,
        "weather_code": code,
        "weather_description": describe_weather_code(code),
        "time": current.get("time"),
    }


class TTLCache:
    """Tiny in-memory cache where each entry expires after ``ttl_seconds``.

    The clock is injectable so tests can advance time without sleeping.
    Not thread-safe and not shared between processes -- fine for this
    portfolio project, noted honestly in the README.
    """

    def __init__(self, ttl_seconds: float = DEFAULT_TTL_SECONDS, clock: ClockFn = time.monotonic):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._store: Dict[object, tuple] = {}  # key -> (expires_at, value)

    def get(self, key: object) -> Optional[object]:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._store[key]
            return None
        return value

    def set(self, key: object, value: object) -> None:
        self._store[key] = (self._clock() + self.ttl_seconds, value)

    def clear(self) -> None:
        self._store.clear()


class WeatherClient:
    """Open-Meteo client with TTL caching and labelled sample fallback.

    ``fetch`` is injectable: tests pass a fake that returns a canned
    payload (or raises), so no test ever touches the network.
    """

    def __init__(
        self,
        fetch: Optional[FetchFn] = None,
        cache: Optional[TTLCache] = None,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: ClockFn = time.monotonic,
    ):
        self._fetch: FetchFn = fetch if fetch is not None else default_fetch
        self._cache = cache if cache is not None else TTLCache(ttl_seconds=ttl_seconds, clock=clock)

    @staticmethod
    def _cache_key(lat: float, lon: float) -> tuple:
        # Round so near-identical coordinates share one cache entry.
        return (round(float(lat), 4), round(float(lon), 4))

    def get_weather(self, lat: float, lon: float) -> Dict[str, object]:
        """Current weather for lat/lon, with ``source`` always set.

        Order: fresh cache entry -> live fetch -> labelled sample
        fallback if the fetch (or parsing) fails. Fallback results are
        deliberately NOT cached, so the next call retries the live API.
        """
        validate_coordinates(lat, lon)
        key = self._cache_key(lat, lon)

        cached = self._cache.get(key)
        if cached is not None:
            result = dict(cached)  # copy: don't mutate the cached entry
            result["source"] = "cache"
            return result

        try:
            payload = self._fetch(build_url(lat, lon))
            result = parse_response(payload, lat, lon)
        except Exception:
            # Any fetch/parse failure degrades to clearly-labelled
            # sample data instead of an error or silently fake numbers.
            fallback: Dict[str, object] = {
                "lat": float(lat),
                "lon": float(lon),
                **FALLBACK_SAMPLE,
                "source": "fallback-sample",
                "note": FALLBACK_NOTE,
            }
            return fallback

        result["source"] = "live"
        self._cache.set(key, dict(result))
        return result

    def get_preset_cities(self) -> List[Dict[str, object]]:
        """Weather for each preset city, labelled with city/country."""
        results: List[Dict[str, object]] = []
        for preset in PRESET_CITIES:
            weather = self.get_weather(float(preset["lat"]), float(preset["lon"]))
            results.append(
                {
                    "city": preset["city"],
                    "country": preset["country"],
                    **weather,
                }
            )
        return results
