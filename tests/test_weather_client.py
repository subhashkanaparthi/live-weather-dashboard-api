"""Unit tests for the core weather client.

No real network: every test injects a fake fetch function (or tests a
pure function), so the suite runs offline with the standard library
alone -- FastAPI does not need to be installed.

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

import unittest
import urllib.error
import urllib.parse

from app.weather_client import (
    BASE_URL,
    FALLBACK_SAMPLE,
    PRESET_CITIES,
    TTLCache,
    WeatherClient,
    build_url,
    describe_weather_code,
    parse_response,
)

DUBAI_LAT, DUBAI_LON = 25.2048, 55.2708

# Canned Open-Meteo-shaped payload (sample values, as returned by a fake).
SAMPLE_PAYLOAD = {
    "latitude": 25.1875,
    "longitude": 55.25,
    "timezone": "Asia/Dubai",
    "current_units": {
        "time": "iso8601",
        "temperature_2m": "°C",
        "wind_speed_10m": "km/h",
        "weather_code": "wmo code",
    },
    "current": {
        "time": "2026-12-24T12:00",
        "temperature_2m": 27.4,
        "wind_speed_10m": 14.2,
        "weather_code": 1,
    },
}


class FakeClock:
    """Manually advanced clock, so cache-expiry tests never sleep."""

    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class CountingFetch:
    """Fake fetch: records URLs, returns a canned payload (copy)."""

    def __init__(self, payload=None):
        self.payload = SAMPLE_PAYLOAD if payload is None else payload
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        # Deep-enough copy so a test mutating a result can't leak state.
        import copy

        return copy.deepcopy(self.payload)


class TestBuildUrl(unittest.TestCase):
    def test_url_targets_open_meteo_forecast_endpoint(self):
        url = build_url(DUBAI_LAT, DUBAI_LON)
        self.assertTrue(url.startswith(BASE_URL + "?"))
        self.assertEqual(BASE_URL, "https://api.open-meteo.com/v1/forecast")

    def test_url_contains_coordinates_and_current_fields(self):
        url = build_url(DUBAI_LAT, DUBAI_LON)
        params = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(params["latitude"], [str(DUBAI_LAT)])
        self.assertEqual(params["longitude"], [str(DUBAI_LON)])
        current = params["current"][0]
        for field in ("temperature_2m", "wind_speed_10m", "weather_code"):
            self.assertIn(field, current)
        self.assertEqual(params["timezone"], ["auto"])

    def test_invalid_coordinates_raise(self):
        for lat, lon in [(91, 0), (-91, 0), (0, 181), (0, -181)]:
            with self.subTest(lat=lat, lon=lon):
                with self.assertRaises(ValueError):
                    build_url(lat, lon)


class TestParseResponse(unittest.TestCase):
    def test_parses_current_weather(self):
        result = parse_response(SAMPLE_PAYLOAD, DUBAI_LAT, DUBAI_LON)
        self.assertEqual(result["temperature_c"], 27.4)
        self.assertEqual(result["wind_speed_kmh"], 14.2)
        self.assertEqual(result["weather_code"], 1)
        self.assertEqual(result["weather_description"], "Mainly clear")
        self.assertEqual(result["time"], "2026-12-24T12:00")
        # Coordinates come from the payload (nearest grid point).
        self.assertEqual(result["lat"], 25.1875)
        self.assertEqual(result["lon"], 55.25)

    def test_missing_current_block_raises(self):
        with self.assertRaises(ValueError):
            parse_response({"latitude": 1, "longitude": 2}, DUBAI_LAT, DUBAI_LON)

    def test_missing_field_raises(self):
        payload = {"current": {"temperature_2m": 20.0}}
        with self.assertRaises(ValueError):
            parse_response(payload, DUBAI_LAT, DUBAI_LON)

    def test_describe_weather_code(self):
        self.assertEqual(describe_weather_code(0), "Clear sky")
        self.assertEqual(describe_weather_code(95), "Thunderstorm")
        self.assertEqual(describe_weather_code(12345), "Unknown")
        self.assertEqual(describe_weather_code(None), "Unknown")


class TestTTLCache(unittest.TestCase):
    def test_hit_then_expiry(self):
        clock = FakeClock()
        cache = TTLCache(ttl_seconds=60, clock=clock)
        cache.set("k", "v")
        self.assertEqual(cache.get("k"), "v")
        clock.advance(59)
        self.assertEqual(cache.get("k"), "v")
        clock.advance(2)  # now past the 60s TTL
        self.assertIsNone(cache.get("k"))

    def test_missing_key_returns_none(self):
        self.assertIsNone(TTLCache(clock=FakeClock()).get("nope"))


class TestWeatherClient(unittest.TestCase):
    def test_live_fetch_marks_source_live(self):
        fetch = CountingFetch()
        client = WeatherClient(fetch=fetch, clock=FakeClock())
        result = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(result["source"], "live")
        self.assertEqual(result["temperature_c"], 27.4)
        self.assertEqual(len(fetch.urls), 1)
        self.assertTrue(fetch.urls[0].startswith(BASE_URL))

    def test_second_call_is_cache_hit_without_refetch(self):
        fetch = CountingFetch()
        client = WeatherClient(fetch=fetch, ttl_seconds=600, clock=FakeClock())
        first = client.get_weather(DUBAI_LAT, DUBAI_LON)
        second = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(first["source"], "live")
        self.assertEqual(second["source"], "cache")
        self.assertEqual(second["temperature_c"], first["temperature_c"])
        self.assertEqual(len(fetch.urls), 1)  # fetched only once

    def test_cache_expiry_refetches_live(self):
        fetch = CountingFetch()
        clock = FakeClock()
        client = WeatherClient(fetch=fetch, ttl_seconds=60, clock=clock)
        client.get_weather(DUBAI_LAT, DUBAI_LON)
        clock.advance(61)  # past TTL
        result = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(result["source"], "live")
        self.assertEqual(len(fetch.urls), 2)

    def test_different_coordinates_are_cached_separately(self):
        fetch = CountingFetch()
        client = WeatherClient(fetch=fetch, clock=FakeClock())
        client.get_weather(DUBAI_LAT, DUBAI_LON)
        result = client.get_weather(51.5074, -0.1278)  # London
        self.assertEqual(result["source"], "live")
        self.assertEqual(len(fetch.urls), 2)

    def test_fallback_sample_on_fetch_error(self):
        def failing_fetch(url):
            raise urllib.error.URLError("simulated network failure")

        client = WeatherClient(fetch=failing_fetch, clock=FakeClock())
        result = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(result["source"], "fallback-sample")
        self.assertEqual(result["temperature_c"], FALLBACK_SAMPLE["temperature_c"])
        self.assertEqual(result["lat"], DUBAI_LAT)
        self.assertEqual(result["lon"], DUBAI_LON)
        self.assertIn("SAMPLE", result["note"])

    def test_fallback_on_malformed_payload(self):
        client = WeatherClient(fetch=lambda url: {"unexpected": True}, clock=FakeClock())
        result = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(result["source"], "fallback-sample")

    def test_fallback_is_not_cached_so_next_call_retries(self):
        calls = {"count": 0}

        def flaky_fetch(url):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError("simulated outage")
            import copy

            return copy.deepcopy(SAMPLE_PAYLOAD)

        client = WeatherClient(fetch=flaky_fetch, clock=FakeClock())
        first = client.get_weather(DUBAI_LAT, DUBAI_LON)
        second = client.get_weather(DUBAI_LAT, DUBAI_LON)
        self.assertEqual(first["source"], "fallback-sample")
        self.assertEqual(second["source"], "live")
        self.assertEqual(calls["count"], 2)

    def test_invalid_coordinates_raise_instead_of_fallback(self):
        client = WeatherClient(fetch=CountingFetch(), clock=FakeClock())
        with self.assertRaises(ValueError):
            client.get_weather(999, 0)


class TestPresetCities(unittest.TestCase):
    def test_preset_cities_include_labelled_dubai(self):
        names = [c["city"] for c in PRESET_CITIES]
        self.assertIn("Dubai", names)
        dubai = next(c for c in PRESET_CITIES if c["city"] == "Dubai")
        self.assertEqual(dubai["country"], "United Arab Emirates")

    def test_get_preset_cities_labels_each_result(self):
        fetch = CountingFetch()
        client = WeatherClient(fetch=fetch, clock=FakeClock())
        results = client.get_preset_cities()
        self.assertEqual(len(results), len(PRESET_CITIES))
        self.assertEqual(len(fetch.urls), len(PRESET_CITIES))
        for result, preset in zip(results, PRESET_CITIES):
            self.assertEqual(result["city"], preset["city"])
            self.assertEqual(result["country"], preset["country"])
            self.assertEqual(result["source"], "live")


if __name__ == "__main__":
    unittest.main()
