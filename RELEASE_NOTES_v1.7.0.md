# OkoNebo v1.7.0 — Storm Tracks (2026-12-05)

This release adds radar-tracked storm cells to the map and tells you which of them are heading for the places you monitor. It also includes everything prepared as v1.6.0, which was merged but never tagged: see [RELEASE_NOTES_v1.6.0.md](RELEASE_NOTES_v1.6.0.md) and read its upgrade notes first if you are coming from v1.3.0.

## Upgrade notes

- **Webhook payloads gain a `content_safety` field.** Nothing is removed or renamed. See [docs/webhooks.md](docs/webhooks.md).
- **`GET /api/debug` no longer returns the configured location to non-admins.** `lat`, `lon` and `label` are `null` with `location_redacted: true`. Admins, and every caller when authentication is disabled, see them as before.
- **Clicking a warning polygon no longer zooms the map.** It opens the popup. Clicking an alert card in the list still zooms to its polygon.
- **Current conditions may come from a neighbouring NWS station** when the nearest one is running late. The payload says so with `station_fallback` and `nearest_station_id`.
- **Storm tracks cover the United States only**, and they are estimates. See below.

## Storm tracks (new)

- **A `Tracks` toggle on the map**, next to Alerts and Fires. Off by default; the choice is remembered.
- **Each significant storm cell gets a cone** covering the next hour at its current motion, with a mark every 15 minutes. Rotating storms are magenta, hail cores blue, other strong cells green, with a legend.
- **Closest approach.** A cell on a line toward a monitored location says so in its popup: how near it passes and when.
- **An Approaching Storms list** in the sidebar names the cells heading for your locations, worst hazard first, including ones still off screen. Click one to go to it.
- **Less clutter when zoomed out.** Ordinary cells are hidden at wide zoom; rotating storms, hail cores and approaching cells are always drawn, and the legend says how many are hidden.
- **New `GET /api/storm-tracks`.** See [docs/api-reference.md](docs/api-reference.md).

Tracks are straight-line projections of radar motion, from the NEXRAD storm-attribute table via the Iowa Environmental Mesonet. They are not NWS forecasts. Storms turn, split and change speed, and anything more than an hour out is marked as rough. Tracks never affect the threat tier or notifications. For decisions about safety, follow NWS warnings.

## Alerts and the map

- **Every warning polygon in the map view is now listed and drawn.** The in-view lookup sampled five points and missed warnings that sat between them.
- **The watch loop reads alerts from upstream every cycle.** It had been acting on the previous minute's cached copy, so a new warning could take about two minutes to notify instead of one. `/api/threat` now reports honestly when alert data was last fetched.
- **Warning polygons stand out over radar**, with a white edge and a heavier line.
- **Alert popups stay open.** They used to close whenever the map moved or alerts refreshed. Long popups scroll.
- **Internal map-sample labels are no longer shown** as monitored locations in popups and alert cards.

## Reliability

- **Stale-station fallback** for NWS current conditions, as described above. No extra upstream calls in the normal case.

## Security and privacy

- **Upstream alert text is screened on automated paths.** Agent tokens reading `/api/alerts` or `/api/threat` get an `X-Content-Safety` header; webhooks carry `content_safety`; invisible characters are stripped from webhook and push text. Visible alert text is never altered or dropped, and high-risk findings are logged for the operator.
- **The storm-cell feed is treated as untrusted input.** Every field is coerced to a number or matched against a whitelist before it leaves the server.
- **Example values in the setup and support guides are now generic placeholders.**
- **`/api/debug` location is admin-only**, as noted above.

## Known limits

- Push and webhook delivery are covered by automated tests with mocked transports. Subscribe a device and use Test Alert to confirm delivery on your install.
- After upgrading, the stale-station fallback starts working for a location once its cached station lookup refreshes, which can take up to 24 hours.
