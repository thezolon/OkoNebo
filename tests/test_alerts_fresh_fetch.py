"""The threat watcher must read alerts from upstream, not from the cache.

The shared cache answers an expired key from its old value and refreshes behind
the caller. That is right for a page load. For a loop that polls once a minute
it means acting on the previous minute's alerts every time, so the watcher asks
for fresh=True and only that path may move the "last really fetched" time.
"""

import unittest
from unittest.mock import AsyncMock, patch

from app import weather_client as wc

LOCATIONS = [{"lat": 40.0, "lon": -90.0, "label": "Home"}]


def _feature(alert_id: str, event: str) -> dict:
    return {
        "id": alert_id,
        "geometry": None,
        "properties": {
            "event": event,
            "severity": "Severe",
            "urgency": "Immediate",
            "certainty": "Observed",
            "sent": "2026-01-01T00:00:00+00:00",
            "effective": "2026-01-01T00:00:00+00:00",
        },
    }


class FreshAlertFetchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        wc.reset_runtime_telemetry()
        self._real_cache = wc._cache
        self._real_stamp = wc._ALERTS_FETCHED_AT
        wc._cache = wc.HybridTTLCache(db_path=":memory:")
        wc._ALERTS_FETCHED_AT = None
        self.addCleanup(self._restore)

    def _restore(self):
        for task in list(wc._BACKGROUND_REFRESH_TASKS):
            task.cancel()
        wc._BACKGROUND_REFRESH_TASKS.clear()
        wc._cache = self._real_cache
        wc._ALERTS_FETCHED_AT = self._real_stamp
        wc.reset_runtime_telemetry()

    async def test_fresh_reads_upstream_even_when_the_cache_is_warm(self):
        upstream = AsyncMock(
            side_effect=[
                {"features": [_feature("a1", "Wind Advisory")]},
                {"features": [_feature("a1", "Wind Advisory"), _feature("w1", "Tornado Warning")]},
            ]
        )
        with patch("app.weather_client._get", new=upstream):
            first = await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
            second = await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
        self.assertEqual([a["id"] for a in first], ["a1"])
        self.assertEqual(sorted(a["id"] for a in second), ["a1", "w1"])
        self.assertEqual(upstream.await_count, 2)

    async def test_cached_read_does_not_call_upstream_or_move_the_stamp(self):
        upstream = AsyncMock(return_value={"features": [_feature("a1", "Wind Advisory")]})
        with patch("app.weather_client._get", new=upstream):
            await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
            stamp = wc.get_alerts_fetched_at()
            self.assertIsNotNone(stamp)
            cached = await wc.get_alerts_multi(LOCATIONS, "test-agent")
        self.assertEqual([a["id"] for a in cached], ["a1"])
        self.assertEqual(upstream.await_count, 1)
        self.assertEqual(wc.get_alerts_fetched_at(), stamp)

    async def test_fresh_result_is_what_page_loads_then_see(self):
        upstream = AsyncMock(return_value={"features": [_feature("w1", "Tornado Warning")]})
        with patch("app.weather_client._get", new=upstream):
            await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
            page = await wc.get_alerts_multi(LOCATIONS, "test-agent")
        self.assertEqual([a["id"] for a in page], ["w1"])
        self.assertEqual(page[0]["monitored_locations"], ["Home"])

    async def test_failed_fresh_fetch_raises_and_leaves_the_stamp_alone(self):
        ok = AsyncMock(return_value={"features": []})
        with patch("app.weather_client._get", new=ok):
            await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
        stamp = wc.get_alerts_fetched_at()
        with patch("app.weather_client._get", new=AsyncMock(side_effect=RuntimeError("upstream down"))):
            with self.assertRaises(RuntimeError):
                await wc.get_alerts_multi(LOCATIONS, "test-agent", fresh=True)
        self.assertEqual(wc.get_alerts_fetched_at(), stamp)

    async def test_stamp_is_unset_until_a_fresh_fetch_succeeds(self):
        with patch("app.weather_client._get", new=AsyncMock(return_value={"features": []})):
            await wc.get_alerts_multi(LOCATIONS, "test-agent")
        self.assertIsNone(wc.get_alerts_fetched_at())


if __name__ == "__main__":
    unittest.main()
