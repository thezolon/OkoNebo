# Browser Push Notifications

OkoNebo can send **Web Push notifications** to browsers that have subscribed, sent automatically by the server when the weather threat level changes or a warning is issued. No browser needs to be open: the server checks for alerts on its own schedule (every 60 seconds by default, `THREAT_WATCH_INTERVAL_SEC`). No third-party push service is required — push is delivered directly using the Web Push protocol and VAPID keys stored on your server.

---

## Prerequisites

- The server must be reachable over **HTTPS** (or `localhost`) for the browser to allow push subscriptions. Self-signed certs work for local use; Let's Encrypt or Caddy are recommended for LAN/WAN deployments.
- Auth must be enabled to manage push subscriptions via the API — see [authentication.md](authentication.md).
- The `py_vapid` or `pywebpush` library must be available in the container (`pywebpush` is listed in `requirements.txt`).

---

## How It Works

1. The server generates a **VAPID key pair** on first use and stores it in the encrypted settings store.
2. The browser fetches the VAPID public key from `GET /api/push/config`.
3. The browser subscribes using the Web Push API and posts the subscription object to `POST /api/push/subscribe`.
4. The server stores the subscription in the encrypted settings store.
5. When a notification is due (see [webhooks.md](webhooks.md) for the threat tiers and legacy levels), the server sends a push message to all stored subscriptions.
6. The browser's service worker receives the push and shows a notification.

---

## Enabling Push in the Browser

The **Admin → Notifications** panel handles setup:

1. Click **Enable Push Notifications**.
2. Your browser prompts for notification permission — allow it.
3. The subscription is stored server-side automatically.
4. Click **Test Push** to send a test notification immediately.

No configuration beyond the in-app panel is required.

---

## API Endpoints

### Push configuration (public)

```
GET /api/push/config
```

```json
{
  "supported": true,
  "vapid_public_key": "BNabc...",
  "subscription_count": 2,
  "configured": true
}
```

### Subscribe a browser

```
POST /api/push/subscribe
Content-Type: application/json

{
  "endpoint": "https://fcm.googleapis.com/fcm/send/...",
  "keys": {
    "p256dh": "...",
    "auth": "..."
  }
}
```

This is typically called by the in-app JavaScript, not manually. Multiple subscriptions (different browsers/devices) are stored independently by endpoint URL.

### Unsubscribe a browser

```
DELETE /api/push/subscribe
Content-Type: application/json

{ "endpoint": "https://fcm.googleapis.com/fcm/send/..." }
```

---

## When a push is sent

- A **threat-level transition** whose new legacy level is `approaching` or `active`. Going back to `default` sends a webhook but no push.
- Every **individual warning-tier alert** the first time it is seen, and again if it escalates (for example warning to emergency).

## Push Notification Payload

The notification title names the hazard first (for example `Tornado Warning`); the body is the alert headline, or `until <expiry time>` when there is no headline. A repeat for the same alert replaces the earlier notification instead of stacking (alert pushes use the tag `okonebo-alert-<alert id>`).

The message also carries a `data` object, which is the same JSON a webhook receives (`threat_level_transition` or `alert_issued`; see [webhooks.md](webhooks.md)):

```json
{
  "title": "Tornado Warning",
  "body": "Tornado Warning issued for Example County",
  "tag": "okonebo-alert-example-alert-id",
  "url": "/",
  "data": { "event": "alert_issued", "tier": "emergency", "current_level": "active" }
}
```

The `data` object includes the same `content_safety` field as webhooks. Invisible Unicode characters are removed from the title and body; visible text is never altered.

The browser's service worker is responsible for rendering the notification.

---

## VAPID Keys

VAPID keys are generated automatically on first push use and stored in `secure_settings.db`. They are tied to your server — if you reset the settings store, all existing browser subscriptions become invalid and browsers must re-subscribe.

To inspect push configuration:

```bash
docker exec okonebo python3 -c "
from app.secure_settings import SecureSettingsStore
s = SecureSettingsStore('secure_settings.db')
print(s.get('push.vapid_public_key'))
"
```

---

## Troubleshooting

| Symptom | Check |
|---------|-------|
| "Push not supported" in the UI | Browser or connection does not meet HTTPS requirement |
| Test push appears but live alerts don't | Confirm alerts are actually in effect for a monitored location (check `/api/threat`) |
| Notification permission was denied | Re-enable in browser site settings; the server cannot re-prompt after denial |
| "subscription_count: 0" after subscribing | Check browser console for Web Push subscription errors; ensure VAPID public key round-trips correctly |
| Old devices no longer receive pushes | Subscriptions expire; re-subscribe from the admin panel |
