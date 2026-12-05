"""Push delivery: concurrent, isolated per subscriber, and off the event loop."""

import threading
import unittest
from unittest.mock import patch

from app import main


class PushDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_failure_for_one_subscriber_does_not_stop_others(self):
        subs = [{"endpoint": f"https://fcm.googleapis.com/fcm/send/{i}"} for i in range(3)]
        delivered: list[str] = []

        async def fake_send(subscription, payload):
            if subscription["endpoint"].endswith("/1"):
                raise RuntimeError("boom")
            delivered.append(subscription["endpoint"])
            return not subscription["endpoint"].endswith("/2")  # /2 is gone (404/410)

        with (
            patch("app.main._load_push_subscriptions", return_value=subs),
            patch("app.main._send_push_notification", new=fake_send),
            patch("app.main._save_push_subscriptions") as save_mock,
        ):
            await main._send_push_notifications({"title": "t"})

        self.assertEqual(sorted(delivered), [subs[0]["endpoint"], subs[2]["endpoint"]])
        # The erroring subscriber is kept; the expired one is pruned.
        save_mock.assert_called_once_with([subs[0], subs[1]])

    async def test_webpush_runs_off_the_event_loop(self):
        seen: list[int] = []

        def fake_webpush(**kwargs):
            seen.append(threading.get_ident())

        with (
            patch("app.main._get_or_create_push_vapid_keys", return_value=("pub", "priv")),
            patch("app.main._push_vapid_subject", return_value="mailto:test@example.com"),
            patch("app.main.webpush", new=fake_webpush),
        ):
            ok = await main._send_push_notification({"endpoint": "https://fcm.googleapis.com/x"}, {"a": 1})

        self.assertTrue(ok)
        self.assertNotEqual(seen[0], threading.get_ident())


if __name__ == "__main__":
    unittest.main()
