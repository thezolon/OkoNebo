# Architecture Overview

OkoNebo is a self-hostable weather web application built on:

- **Backend**: FastAPI (Python; the Docker image is `python:3.12-slim`), served via Uvicorn.
- **Frontend**: Vanilla HTML/CSS/JavaScript — no build step, no framework.
- **Persistence**: SQLite via `cache_db.py` (weather cache) and `secure_settings.py` (encrypted settings).
- **Deployment**: Docker Compose (single container, host port `8888` mapped to container port `8000`).

## Directory Structure

```
OkoNebo/
├── app/
│   ├── main.py            # FastAPI application, routes, middleware, background cache warm
│   ├── weather_client.py  # All upstream provider HTTP clients + caching
│   ├── secure_settings.py # Fernet-encrypted settings store (SQLite), PBKDF2-derived key
│   ├── cache_db.py        # Adaptive-TTL SQLite weather cache
│   ├── storm.py           # Local storm activity heuristic (alerts, gust, pressure)
│   ├── astro.py           # Sunrise/sunset and moon phase
│   ├── comfort.py         # Derived (computed, not measured) comfort and heat values
│   ├── content_safety.py  # Screening of untrusted upstream content
│   ├── redaction.py       # Secret scrubbing for logs and error text
│   └── static/            # Frontend served as static files
│       ├── index.html
│       ├── css/style.css
│       └── js/app.js
├── scripts/
│   ├── test_harness.sh    # Full quality gate (venv + Docker)
│   ├── security_check.py  # Secret leak scanner
│   ├── mcp_server.py      # MCP adapter exposing weather endpoints to agent runtimes
│   ├── reset.sh           # Linux/macOS factory reset helper
│   └── checksums.sh       # Release checksum generator
├── tests/                 # unittest suite (run with `python -m unittest discover -s tests`)
│   ├── test_provider_fallback.py        # Provider fallback + auth guard tests
│   ├── test_provider_hedging.py         # Hedged provider requests (current, forecast, hourly)
│   ├── test_stale_while_revalidate.py   # Stale-served readings and their age bounds
│   ├── test_cache_db.py                 # SQLite cache TTLs and storage
│   ├── test_content_safety.py           # Untrusted-content screening
│   ├── test_secure_settings_kdf.py      # Settings key derivation
│   ├── test_setup_auth_integration.py   # Setup/auth integration tests
│   ├── test_storm_index.py              # Storm heuristic
│   ├── test_comfort.py                  # Comfort and heat values
│   ├── integration_smoke.py             # Live API smoke tests
│   └── frontend_smoke.py                # Frontend setup/radar control smoke tests
├── .github/workflows/ci.yml        # GitHub Actions CI
├── start.sh               # Linux/macOS Docker start helper
├── start.bat              # Windows Docker start helper
├── health-check.ps1       # Windows health probe
├── reset.ps1              # Windows factory reset helper
├── config.yaml            # Location, auth, provider toggles
├── docker-compose.yml
└── Dockerfile
```

## Request Flow

```
Browser → FastAPI middleware (auth-guard → rate-limit → CORS)
       → Route handler (api_current / api_forecast / api_hourly / ...)
       → Provider fallback chain (nws → weatherapi → tomorrow → visualcrossing → meteomatics)
       → weather_client.py (HybridTTLCache → upstream HTTP)
       → Response with source annotation
```

## Provider Fallback Architecture

Each weather endpoint (current conditions, forecast, hourly) attempts providers in a deterministic order.  The first provider that returns a valid payload wins.  Errors are collected and returned in the 502 response if all providers fail.

How the chain is walked differs by endpoint:

- **`/api/current`, `/api/forecast` and `/api/hourly` are hedged.** All three build their candidate list with `_provider_candidates` (provider order, enabled check, key check) and fetch through `_fetch_hedged`. The preferred provider starts alone; the next is started only if the ones already running have not answered within `PROVIDER_HEDGE_DELAY_SEC` (1.5 s) or the running ones have failed. The whole chain is bounded by `PROVIDER_DEADLINE_SEC` (8 s), which sits inside the browser's 20 s abort; on expiry, or if every provider fails, the endpoint returns 502 listing the providers attempted and their redacted errors. Losing in-flight requests are cancelled. Hedging, rather than a full fan-out, keeps paid or quota-limited providers from being called on every healthy request. The first good answer wins; results from several providers are not blended.

```
/api/current   : nws → weatherapi → tomorrow → visualcrossing → meteomatics
/api/forecast  : nws → weatherapi → tomorrow → visualcrossing
/api/hourly    : nws → weatherapi → tomorrow → visualcrossing
/api/metar     : aviationweather (keyless only, no fallback)
/api/tides     : noaa_tides (keyless only, no fallback)
```

Providers are enabled/disabled per-install via the settings API or Setup panel.  Keyed providers are only attempted when a valid API key is configured.

## Provider Capability Matrix

| Provider         | Current | Forecast | Hourly | Alerts | METAR | Tides | Key Required |
|-----------------|---------|----------|--------|--------|-------|-------|--------------|
| NWS             | ✓       | ✓        | ✓      | ✓      |       |       | No           |
| WeatherAPI      | ✓       | ✓        | ✓      |        |       |       | Yes          |
| Tomorrow.io     | ✓       | ✓        | ✓      |        |       |       | Yes          |
| Visual Crossing | ✓       | ✓        | ✓      |        |       |       | Yes          |
| Meteomatics     | ✓       |          |        |        |       |       | Yes (user:pw)|
| OpenWeather     |         |          |        |        |       |       | Yes (OWM 3.0)|
| PWS             |         |          |        |        |       |       | Yes          |
| AviationWeather |         |          |        |        | ✓     |       | No           |
| NOAA Tides      |         |          |        |        |       | ✓     | No           |

## Caching Strategy

`HybridTTLCache` stores weather data in both an in-memory dict and SQLite:

| Data type       | Memory TTL | SQLite TTL | Adaptive (storm)|
|----------------|-----------|-----------|-----------------|
| Current obs     | 5 min     | 5 min     | 2 min           |
| Forecast        | 15 min    | 15 min    | 5 min           |
| Hourly          | 15 min    | 15 min    | 5 min           |
| Alerts          | 5 min     | 5 min     | 2 min           |
| METAR           | 10 min    | 10 min    | —               |
| Tides           | 30 min    | 30 min    | —               |

When NWS active alerts are present, cache TTLs shrink to keep data fresher during weather events.

**Stale-while-revalidate.** Once a key has been fetched successfully, an expired reading is served immediately and refreshed in the background, so a slow provider no longer blanks the UI. A stale reading is only served while it is younger than `max(6 × TTL, 15 min)`, capped at `STALE_WHILE_REVALIDATE_CAP_SEC` (1 hour). Past that, or for a cold key, the caller waits for a real fetch.

**Background cache warm.** A loop in `main.py` (`_cache_warm_loop` running `_run_cache_warm_cycle`) pre-fetches the current-conditions and related keys for the configured location. Its interval comes from `background_warm_interval_seconds` in the runtime settings (default 120 s) and is clamped to 30–900 s.

## Authentication

Auth is **disabled by default**.  When enabled (`auth.enabled: true` in config or settings):

- HMAC-SHA256 signed tokens (24-hour default TTL).
- Admin role: read + write (`POST /api/settings`, provider key management).
- Viewer role: read-only.
- Token revocation via `POST /api/auth/logout`. The denylist is persisted in the secure settings store, so revocations survive a restart, and expired entries are pruned.
- Login brute-force protection: 10 attempts per 5-minute window per IP.

## Security Hardening

- API keys are never included in JSON responses.
- Encrypted settings store uses Fernet (AES-128-CBC + HMAC-SHA256), with the key derived from the seed via PBKDF2-HMAC-SHA256 (600,000 iterations) and a per-install salt.
- `scripts/security_check.py` scans for leaked keys in config/env before any release.
- Rate limiter: 800 requests per 60-second window per IP.
- OWM tiles proxied server-side so the API key never reaches the browser.
