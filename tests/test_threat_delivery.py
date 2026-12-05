"""Delivery wiring for app/threat.py: webhooks, push, HA sensor, watch loop, /api/threat."""
import unittest
from unittest.mock import AsyncMock, patch

from app import main, threat


def _alert(aid, event, severity, **extra):
    return {"id": aid, "event": event, "severity": severity, **extra}


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._orig = main._THREAT_MONITOR
        self._state: dict = {}
        main._THREAT_MONITOR = threat.ThreatMonitor(
            lambda: self._state or None, lambda value: self._state.update(value)
        )
        self.hooks = [{"enabled": True, "url": "https://hooks.example.test/a"}, {"enabled": False, "url": "https://x.test"}]

    async def asyncTearDown(self):
        main._THREAT_MONITOR = self._orig

    async def _run(self, alerts):
        with (
            patch("app.main._load_webhooks", return_value=self.hooks),
            patch("app.main._send_push_notifications", new=AsyncMock()) as push,
            patch("app.main._fire_webhook", new=AsyncMock()) as hook,
        ):
            await main._check_threat_transition_and_fire_webhooks(alerts)
        return push, hook

    async def test_advisory_then_warning_sends(self):
        adv = _alert("w1", "Wind Advisory", "Minor")
        push, hook = await self._run([adv])
        push.assert_awaited_once()  # approaching is pushed, as before
        self.assertEqual(hook.await_args.args[1]["current_level"], "approaching")
        push, hook = await self._run([adv, _alert("t1", "Tornado Warning", "Extreme")])
        push.assert_awaited_once()
        sent = hook.await_args.args[1]
        self.assertEqual(sent["event"], "threat_level_transition")
        self.assertEqual(sent["previous_level"], "approaching")
        self.assertEqual(sent["current_level"], "active")
        self.assertEqual(sent["alerts"][0]["event"], "Tornado Warning")
        self.assertEqual(hook.await_count, 1)  # disabled hook skipped

    async def test_alert_issued_payload_and_push_tag(self):
        w1 = _alert("w1", "Severe Thunderstorm Warning", "Severe")
        await self._run([w1])
        w2 = _alert("w2", "Flash Flood Warning", "Moderate", expires="2026-01-01T05:00:00Z")
        push, hook = await self._run([w1, w2])
        sent = hook.await_args.args[1]
        self.assertEqual(sent["event"], "alert_issued")
        self.assertEqual(sent["tier"], "warning")
        self.assertEqual(sent["current_tier"], "warning")
        self.assertEqual(sent["alert"]["event"], "Flash Flood Warning")
        push_payload = push.await_args.args[0]
        self.assertEqual(push_payload["tag"], "okonebo-alert-w2")
        self.assertEqual(push_payload["title"], "Flash Flood Warning")
        self.assertEqual(push_payload["body"], "until 2026-01-01T05:00:00Z")

    async def test_deescalation_sends_webhook_but_no_push(self):
        await self._run([_alert("t1", "Tornado Warning", "Extreme")])
        push, hook = await self._run([])
        push.assert_not_awaited()
        self.assertEqual(hook.await_args.args[1]["current_level"], "default")

    async def test_failures_never_raise(self):
        with (
            patch("app.main._load_webhooks", return_value=self.hooks),
            patch("app.main._send_push_notifications", new=AsyncMock(side_effect=RuntimeError("boom"))),
            patch("app.main._fire_webhook", new=AsyncMock(side_effect=RuntimeError("boom"))),
        ):
            await main._check_threat_transition_and_fire_webhooks([_alert("t1", "Tornado Warning", "Extreme")])


class HomeAssistantTests(unittest.TestCase):
    def test_states(self):
        cases = [
            ([], ("normal", "none", 0, "none")),
            ([_alert("a", "Wind Advisory", "Minor")], ("approaching", "minor", 1, "advisory")),
            ([_alert("a", "Tornado Watch", "Severe")], ("approaching", "severe", 1, "watch")),
            ([_alert("a", "Severe Thunderstorm Warning", "Severe")], ("active", "severe", 1, "warning")),
        ]
        for alerts, expected in cases:
            self.assertEqual(main._ha_threat_level(alerts), expected)


class WatchLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_cycle_fetches_then_delivers(self):
        alerts = [_alert("t1", "Tornado Warning", "Extreme")]
        with (
            patch("app.main.wc.get_alerts_multi", new=AsyncMock(return_value=alerts)) as fetch,
            patch("app.main._check_threat_transition_and_fire_webhooks", new=AsyncMock()) as deliver,
        ):
            await main._run_threat_watch_cycle()
        fetch.assert_awaited_once()
        # The watcher must bypass the cache; a cached read would be a cycle old.
        self.assertIs(fetch.await_args.kwargs.get("fresh"), True)
        deliver.assert_awaited_once_with(alerts)

    async def test_cycle_survives_fetch_failure(self):
        with (
            patch("app.main.wc.get_alerts_multi", new=AsyncMock(side_effect=RuntimeError("upstream down"))),
            patch("app.main._check_threat_transition_and_fire_webhooks", new=AsyncMock()) as deliver,
        ):
            await main._run_threat_watch_cycle()
        deliver.assert_not_awaited()

    def test_interval_clamped(self):
        for raw, expected in (("5", 30), ("60", 60), ("99999", 600), ("junk", 60)):
            with patch.dict("os.environ", {"THREAT_WATCH_INTERVAL_SEC": raw}):
                self.assertEqual(main._threat_watch_interval_seconds(), expected)


class ThreatRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_shape(self):
        alerts = [_alert("t1", "Tornado Warning", "Extreme", headline="Tornado Warning for Example County")]
        with patch("app.main.wc.get_alerts_multi", new=AsyncMock(return_value=alerts)):
            body = await main.api_threat()
        self.assertEqual(body["tier"], "emergency")
        self.assertEqual(body["level"], "active")
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["top_alert"]["id"], "t1")
        self.assertIn("as_of", body)
        self.assertIsInstance(body["checked_at"], int)

    async def test_route_empty(self):
        with patch("app.main.wc.get_alerts_multi", new=AsyncMock(return_value=[])):
            body = await main.api_threat()
        self.assertEqual((body["tier"], body["level"], body["top_alert"]), ("none", "default", None))

    def test_scope_registered(self):
        self.assertEqual(main.AGENT_SCOPE_BY_PATH["/api/threat"], main.AGENT_SCOPE_BY_PATH["/api/alerts"])


if __name__ == "__main__":
    unittest.main()


class ThreatEndpointFreshnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_never_fetched_is_reported_stale_not_clear(self):
        with (
            patch("app.main.wc.get_alerts_multi", new=AsyncMock(return_value=[])),
            patch("app.main.wc.get_alerts_fetched_at", return_value=None),
        ):
            body = await main.api_threat()
        self.assertEqual(body["tier"], "none")
        self.assertIsNone(body["as_of"])
        self.assertTrue(body["stale"])

    async def test_recent_fetch_is_fresh_and_old_fetch_is_stale(self):
        import time as _time

        now = _time.time()
        with patch("app.main.wc.get_alerts_multi", new=AsyncMock(return_value=[])):
            with patch("app.main.wc.get_alerts_fetched_at", return_value=now - 30):
                fresh = await main.api_threat()
            with patch("app.main.wc.get_alerts_fetched_at", return_value=now - 600):
                old = await main.api_threat()
        self.assertFalse(fresh["stale"])
        self.assertTrue(old["stale"])
        self.assertEqual(old["as_of"], int(now - 600))
