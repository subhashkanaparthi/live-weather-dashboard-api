# Live Weather Dashboard API

A small FastAPI service that serves current weather for any latitude/longitude
— and for a few preset cities — using the [Open-Meteo](https://open-meteo.com)
public forecast API (`https://api.open-meteo.com/v1/forecast`, no API key
required).

> **Honest scope:** this is a **portfolio project** by
> [Manu Subhash Kanaparthi](https://www.linkedin.com/in/subhashkanaparthi),
> built to demonstrate API integration, caching and testable design.
> It is **not production software**: the cache is in-memory and per-process,
> there is no auth, rate limiting or persistence. When the live fetch fails,
> the API returns **clearly-labelled sample fallback data** (see below) —
> those numbers are illustrative placeholders, not real readings.

## How it works

Every weather response carries a `source` field so a consumer can always
tell where the numbers came from:

| `source`            | Meaning                                                        |
| ------------------- | -------------------------------------------------------------- |
| `live`              | Just fetched from Open-Meteo                                   |
| `cache`             | Served from the in-memory TTL cache (default 10 minutes)       |
| `fallback-sample`   | Live fetch failed; **sample data**, with an explanatory `note` |

Fallback results are deliberately **not cached**, so the next request retries
the live API instead of pinning sample data for the whole TTL.

### Architecture

```
app/
  weather_client.py   Core logic, Python standard library ONLY
                      (urllib + json): URL building, response parsing,
                      TTLCache, WeatherClient with injectable fetch,
                      preset cities, labelled sample fallback
  main.py             Thin FastAPI layer: three GET endpoints that
                      delegate to WeatherClient
tests/
  test_weather_client.py
                      unittest suite; fetch is mocked/injected in every
                      test, so tests never touch the network and need
                      no third-party packages
```

The split is deliberate: the core client/cache/parsing has zero third-party
dependencies and an injectable `fetch` function, which is what makes it
fully unit-testable offline. FastAPI only handles HTTP and query validation.

## Endpoints

| Endpoint          | Description                                                                 |
| ----------------- | --------------------------------------------------------------------------- |
| `GET /health`     | Liveness check: `{"status": "ok", ...}`                                     |
| `GET /weather`    | Current weather for `?lat=&lon=` — temperature (°C), wind speed (km/h), WMO weather code + description, observation time, `source` |
| `GET /weather/cities` | Current weather for preset cities (Dubai, Abu Dhabi, London, Mumbai, New York), each labelled with city/country and its own `source` |

Example `/weather` response (values illustrative):

```json
{
  "lat": 25.1875,
  "lon": 55.25,
  "temperature_c": 27.4,
  "wind_speed_kmh": 14.2,
  "weather_code": 1,
  "weather_description": "Mainly clear",
  "time": "2026-12-24T12:00",
  "source": "live"
}
```

## Run it

Requires Python 3.10+. The core and tests need nothing beyond the standard
library; only the HTTP layer needs FastAPI/uvicorn:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then, in another terminal:

```bash
# Health check
curl http://127.0.0.1:8000/health

# Current weather for Dubai (25.2048, 55.2708)
curl "http://127.0.0.1:8000/weather?lat=25.2048&lon=55.2708"

# Repeat the same call within 10 minutes -> "source": "cache"

# Preset cities, including Dubai
curl http://127.0.0.1:8000/weather/cities
```

Interactive API docs are at `http://127.0.0.1:8000/docs` while it runs.
No API key or environment variables are needed — Open-Meteo's public
forecast endpoint is keyless.

## Tests

Standard-library `unittest`, fetch mocked in every test (no real network,
FastAPI not required):

```bash
python3 -m unittest discover -s tests -v
```

Coverage includes:

- URL building (endpoint, coordinates, requested current fields, timezone)
  and coordinate validation
- Response parsing (temperature/wind/weather code, descriptions,
  malformed-payload errors)
- TTL cache hit (second call served from cache, fetch called once) and
  expiry (fake clock advanced past TTL, live refetch)
- Fallback on fetch error and on malformed payload
  (`source: "fallback-sample"`, sample note, fallback not cached)
- Preset cities include labelled Dubai; each result carries city/country

## Skills demonstrated

- **Python** — clean module design, type hints, standard-library HTTP
  (`urllib`) and JSON handling
- **FastAPI** — query-parameter validation, thin HTTP layer over testable core logic
- **Third-party API integration** — Open-Meteo public API, response parsing,
  WMO weather-code mapping
- **Caching** — hand-rolled in-memory TTL cache with injectable clock
- **Resilience / honest degradation** — labelled sample fallback instead of
  errors or silently fabricated data
- **Testing** — dependency injection for the fetch function, mocked network,
  fake clock for time-based behaviour, `unittest`

## Limitations (by design, for a portfolio piece)

- In-memory cache: lost on restart, not shared across workers, not thread-safe
- No authentication, rate limiting, retries/backoff, or persistence
- Current weather only — no hourly/daily forecast endpoints
- Fallback values are fixed sample data, clearly marked as such

## Author

Manu Subhash Kanaparthi — Data Scientist / ML & GenAI Engineer
[linkedin.com/in/subhashkanaparthi](https://www.linkedin.com/in/subhashkanaparthi)

Weather data: [Open-Meteo](https://open-meteo.com) (public API, no key required).

## License

MIT — see [LICENSE](LICENSE).
