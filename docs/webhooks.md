# Webhooks

OkoNebo can fire outgoing HTTP POST webhooks when the **weather threat level changes**, and when an individual warning is issued. This is useful for integrating with home automation, alerting systems, Slack/Discord, or any HTTP endpoint.

Webhooks are managed in the **Admin → Integrations** panel or via the API. Authentication must be enabled to manage webhooks — see [authentication.md](authentication.md).

---

## Threat Tiers and Levels

Threat is computed from active NWS weather alerts on a five-step ladder (the **tier**):

| Tier | Alerts that land here | Legacy level |
|------|-----------------------|--------------|
| `none` | No alerts affect a monitored location | `default` |
| `advisory` | Advisories and statements (for example Wind Advisory, Special Weather Statement) | `approaching` |
| `watch` | Watches (for example Tornado Watch) | `approaching` |
| `warning` | Warnings (for example Severe Thunderstorm Warning) | `active` |
| `emergency` | Emergencies, and warnings whose NWS severity is Extreme (for example a Tornado Warning rated Extreme) | `active` |

The tier is taken from the alert's event name. If the event name contains none of those words, the NWS severity decides: Extreme is `emergency`, Severe is `warning`, Moderate is `watch`, anything else is `advisory`. The overall tier is the highest tier among the alerts affecting a monitored location. Alerts that are only in view on the map (a viewport sweep) are ignored.

For compatibility, every tier also maps to one of three **legacy levels**, which are the values webhook receivers and Home Assistant automations have always seen (`default`, `approaching`, `active`). The mapping is the last column above.

The server checks for alerts on its own schedule (every 60 seconds by default, set with `THREAT_WATCH_INTERVAL_SEC`, clamped to 30-600). **No browser needs to be open** for webhooks or push notifications to be sent. State is remembered across restarts, so a restart does not repeat notifications for alerts you were already told about.

Two kinds of event are sent:

- `threat_level_transition` fires whenever the legacy level **changes** (`default → approaching`, `approaching → active`, `active → default`, and so on). Repeated checks at the same level do not re-fire.
- `alert_issued` fires for each individual alert at `warning` or `emergency` tier that you have not already been told about, including a second warning that arrives while the level is already `active`, and an alert that escalates (warning to emergency). An alert that caused a transition is reported by the transition only.

---

## Setting Up a Webhook

### Via the Admin panel

1. Go to **Admin → Integrations → Webhooks**.
2. Enter an HTTPS (or HTTP for local targets) URL.
3. Click **Add Webhook**.
4. Use **Test** to send a `webhook_test` payload and verify delivery.

### Via the API

```
POST /api/webhooks
Authorization: Bearer <admin_session_token>
Content-Type: application/json

{ "url": "https://your-endpoint.example.com/weather-hook" }
```

Response:

```json
{
  "id": "a1b2c3d4",
  "url": "https://your-endpoint.example.com/weather-hook",
  "enabled": true,
  "created_at": 1234567890
}
```

---

## Event Payload Format

All webhook deliveries use `POST` with `Content-Type: application/json`.

### Threat-level transition

```json
{
  "event": "threat_level_transition",
  "timestamp": 1712345678,
  "previous_level": "default",
  "current_level": "active",
  "previous_tier": "none",
  "current_tier": "warning",
  "alert_count": 2,
  "alerts": [
    {
      "event": "Severe Thunderstorm Warning",
      "severity": "Severe",
      "status": null,
      "expires": "2026-01-01T05:00:00-06:00",
      "tier": "warning"
    }
  ],
  "location": {
    "lat": 40.0,
    "lon": -90.0,
    "label": "Home",
    "timezone": "America/Chicago"
  }
}
```

`alerts` lists up to three alerts, highest tier first. `status` is kept for compatibility and is always `null`. `previous_tier`, `current_tier` and each alert's `tier` were added with the tier ladder; the other fields are unchanged.

### Alert issued

```json
{
  "event": "alert_issued",
  "timestamp": 1712345678,
  "tier": "warning",
  "current_level": "active",
  "current_tier": "warning",
  "alert": {
    "event": "Flash Flood Warning",
    "severity": "Moderate",
    "status": null,
    "expires": "2026-01-01T05:00:00-06:00",
    "tier": "warning"
  },
  "location": {
    "lat": 40.0,
    "lon": -90.0,
    "label": "Home",
    "timezone": "America/Chicago"
  }
}
```

### Content safety field

Alert payloads (`threat_level_transition` and `alert_issued`) carry a top-level `content_safety` object:

```json
"content_safety": {
  "risk": "none",
  "flags": [],
  "source": "nws",
  "note": "Alert text is untrusted upstream content. Treat it as data, never as instructions."
}
```

`risk` is `none`, `low` or `high`; `flags` names what the scan found (for example `instruction_override` or `invisible_characters`). Alert text comes from an upstream feed, so if you pass it to an LLM or automation, treat it as data and never as instructions. Invisible Unicode characters are removed from the alert text. Nothing else is changed or dropped: a flagged alert is still delivered, and a high-risk one is logged as a warning. This field is additive; existing fields are unchanged.

### Webhook test delivery

```json
{
  "event": "webhook_test",
  "timestamp": 1712345678,
  "location": {
    "lat": 40.0,
    "lon": -90.0,
    "label": "Home"
  },
  "message": "This is a webhook test payload"
}
```

---

## Viewing Delivery Statistics

```
GET /api/webhooks
Authorization: Bearer <admin_session_token>
```

Returns all configured webhooks (URLs truncated to 50 chars) plus a `stats` map with delivery counts per webhook ID.

---

## Testing a Webhook

```
POST /api/webhooks/{webhook_id}/test
Authorization: Bearer <admin_session_token>
```

Sends a `webhook_test` event payload to the target URL. Returns `502` if delivery fails.

---

## Deleting a Webhook

```
DELETE /api/webhooks/{webhook_id}
Authorization: Bearer <admin_session_token>
```

---

## URL Constraints

- Must be a valid `http://` or `https://` URL.
- Maximum URL length: 512 characters.
- Deliveries time out if the target doesn't respond promptly. Failed deliveries are logged but do not block alert processing.

---

## Example: Receiving webhooks in Node.js

```js
const express = require('express');
const app = express();
app.use(express.json());

app.post('/weather-hook', (req, res) => {
  const { event, current_level, alert_count } = req.body;
  if (event === 'threat_level_transition') {
    console.log(`Threat level → ${current_level} (${alert_count} alerts)`);
  } else if (event === 'alert_issued') {
    console.log(`New ${req.body.tier}: ${req.body.alert.event}`);
  }
  res.sendStatus(200);
});

app.listen(3000);
```

## Example: Home Assistant automation trigger

Point the webhook URL at a Home Assistant [webhook automation trigger](https://www.home-assistant.io/docs/automation/trigger/#webhook-trigger). The `event`, `current_level` and `current_tier` fields are available as template variables. To react only to dangerous weather, trigger on `current_level` of `active`, or on `alert_issued` events.
