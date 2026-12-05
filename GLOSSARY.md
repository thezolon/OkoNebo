# Glossary

Terms used across OkoNebo's code, docs and interface.

## Threat tier

How dangerous the weather is right now, on a five-step ladder: `none`, `advisory`, `watch`, `warning`, `emergency`. It is set by the most serious monitored alert.

## Threat level (legacy)

The older three-value summary of the threat tier: `default`, `approaching` or `active`. Kept so existing webhook receivers and Home Assistant automations keep working.

_Avoid_: "normal" for the no-alert state (the Home Assistant sensor uses it, but the term is `default`); "status" for tier or level.

## Monitored location

A place the owner has asked OkoNebo to watch, such as Home or Work. Alerts are fetched for these places.

_Avoid_: "viewport" (that is only where the map is looking, not a place being watched).

## Monitored alert

A weather alert that applies to at least one monitored location. Only monitored alerts count toward the threat tier and trigger notifications.

_Avoid_: "local alert", "active alert" when in-view alerts are meant to be excluded.

## In-view alert

A weather alert that applies only to the part of the map currently on screen, not to any monitored location. It is shown on the map but never counted or notified.

_Avoid_: "viewport alert" as a synonym for monitored alert.

## Storm index

A numeric score and label (from Low upward) summarising local storm activity from alerts, current conditions and station readings. It is an explanation aid, separate from the threat tier.

_Avoid_: "threat level" or "threat score" for the storm index.

## Storm Mode

A viewer switch that makes the dashboard refresh its critical data much more often during dangerous weather.

_Avoid_: "alert mode"; do not confuse with the threat tier, which the server computes on its own.
