"""FastAPI layer for the live weather dashboard API.

Thin wrapper only: all fetching, caching, parsing and fallback logic
lives in ``app.weather_client`` (standard-library only, unit-tested
without network). This module just exposes it over HTTP.

Run (after ``pip install -r requirements.txt``)::

    uvicorn app.main:app --reload

Portfolio project by Manu Subhash Kanaparthi -- not production software.
When the live Open-Meteo fetch fails, responses contain clearly-labelled
sample data (``"source": "fallback-sample"``), never silently fake data.
"""

from fastapi import FastAPI, Query

from app.weather_client import WeatherClient

app = FastAPI(
    title="Live Weather Dashboard API",
    description=(
        "Current weather from the Open-Meteo public API (no API key), "
        "with an in-memory TTL cache and clearly-labelled sample "
        "fallback data when the live fetch fails. Portfolio project, "
        "not production."
    ),
    version="0.1.0",
)

client = WeatherClient()


@app.get("/health")
def health() -> dict:
    """Liveness check."""
    return {"status": "ok", "service": "live-weather-dashboard-api"}


@app.get("/weather")
def weather(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Latitude, -90 to 90"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Longitude, -180 to 180"),
) -> dict:
    """Current temperature, wind speed and weather code for lat/lon.

    ``source`` in the response is ``live``, ``cache`` or
    ``fallback-sample`` (sample data, live fetch failed).
    """
    return client.get_weather(lat, lon)


@app.get("/weather/cities")
def weather_cities() -> dict:
    """Current weather for a few preset cities (including Dubai).

    Each entry is labelled with its city/country and its own ``source``
    (``live`` / ``cache`` / ``fallback-sample``).
    """
    return {
        "cities": client.get_preset_cities(),
        "note": (
            "Preset cities; 'source' per city shows whether the reading "
            "is live, cached, or labelled sample fallback data."
        ),
    }
