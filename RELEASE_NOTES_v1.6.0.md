# OkoNebo v1.6.0 — Warnings First (2026-12-05)

This release is about one thing: making dangerous weather hard to miss. Notifications no longer depend on a browser being open, a warning takes over the top of the page, and the dashboard says so plainly when its alert data is stale.

It also rolls up the security and reliability work merged since v1.3.0. Versions 1.4.0 and 1.5.0 were published as release notes but never tagged; if you track tags, this is the first tag since v1.3.0 and it includes everything in those notes.

## Upgrade notes — read these first

- **Home Assistant and webhook consumers: which alerts count as `active` has changed.** `active` now means a warning or emergency is in effect for a monitored location. A watch is `approaching`. Previously any alert with Severe or Extreme severity was `active`, so a Tornado Watch reported `active`; it now reports `approaching`. The level strings themselves are unchanged. Use the new `threat_tier` field if you want to tell a watch from an advisory.
- **New webhook event `alert_issued`.** Sent for each individual warning or emergency, including a second warning that arrives while another alert is already active. Receivers that ignore unknown `event` values need no change.
- **Monitored-location alerts are now fetched every 60 seconds** by the server (previously up to 5 minutes when quiet). Set `THREAT_WATCH_INTERVAL_SEC` (30–600) to change it.
- **Operator telemetry moved.** System Status and the Ops Timeline are no longer in the viewer. System Status is on the admin page; the Ops Timeline, the Compact and Reset Layout buttons and the `Shift+C` shortcut are removed.
- **METAR is no longer fetched in the background.** `/api/metar` still works and is cached on demand.

## Dangerous-weather alerting

- **One threat ladder.** `none`, `advisory`, `watch`, `warning`, `emergency`, computed in one place and used for notifications, cache freshness, the Home Assistant sensor and the viewer. Four separate classifiers that disagreed are gone.
- **The server watches on its own.** Push notifications and webhooks are sent from a background loop. Before, they were only evaluated when a browser requested the alert list, so a closed dashboard meant no notifications.
- **Every warning is announced.** Each warning-tier alert notifies once, and again if it escalates. Before, a Tornado Warning issued while any other alert was active sent nothing.
- **State survives a restart**, so a restart neither repeats nor loses a notification.
- **Push notifications name the hazard** ("Tornado Warning") instead of a generic threat level.
- **New `GET /api/threat`** returns the tier, the top alert, and when alert data was last really fetched, with a `stale` flag.

## Viewer

- **Warning takeover.** A warning or emergency for a monitored location shows as a static full-width block at the top of the page: the event, when it ends, the affected area and the first line of the instructions. The Test Alert button shows the same layout, clearly marked as a test.
- **Alerts refresh every 30 seconds** on their own timer, independent of the 5-minute full refresh.
- **Storm Mode turns itself on** at watch level or above and off when the threat clears. The checkbox still overrides it.
- **Stale data is loud.** The alert panel shows "as of" time. If alert data cannot be refreshed, a bar says the screen may be missing new warnings, and "No active alerts" becomes "Alert status unknown".
- **Alerts for your monitored locations are always listed**, wherever the map is panned. Alerts that are only in the map view are listed after them and marked.
- **The tab title carries the warning**, so a background tab is visible.
- **Times use the dashboard's configured timezone**, including alert expiry times.

## Reliability

- **Forecast and hourly are hedged** the same way current conditions already were: a slow primary provider no longer holds up the page, and a server-side deadline applies.
- **Access log restored.** Every request was logging a traceback instead of the request line.
- **METAR requests fixed.** They were being rejected upstream, and the nearest station is now really the nearest.
- **Push delivery no longer blocks** the server while it sends.

## Security and privacy

- Hardcoded personal-weather-station identifiers were removed from the viewer source, example config and documents. Station names now come from the data provider.
- The admin page escapes server-supplied values before rendering them.
- Three unescaped values in the viewer (map marker label, timezone options, station name) are now escaped.
- `/api/metar` no longer returns upstream error text, which included the request URL.
- Carried from the unreleased 1.4.0 and 1.5.0 notes: the CVE-2026-48710 (BadHost) fix, PBKDF2 key derivation for stored settings, push-registration restrictions, and screening of untrusted upstream content before it reaches a model.

## Dependencies

fastapi 0.162.0, starlette >=1.10.0, uvicorn 0.54.0, cachetools 7.2.7, python-dotenv 1.2.4, cryptography 50.0.2, pywebpush 2.5.0, mcp >=2.3.0.

## For contributors

- `app/threat.py` is the single definition of the threat ladder; `GLOSSARY.md` defines the terms.
- `app/static/js/alerts-core.js` holds the viewer's alert decisions as pure functions, with tests under `tests/js/` run by Node's built-in test runner in CI.
- `ARCHITECTURE.md` and `docs/REMEDIATION_PLAN.md` are brought in line with the code.
