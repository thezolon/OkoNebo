"""NWS current conditions: fall back to a neighbouring station when the nearest one is stale."""

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app import weather_client as wc

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()
BASE = wc.BASE


def _obs(station: str, age_min: float | None, temp_c: float | None = 20.0) -> dict:
    ts = None
    if age_min is not None:
        ts = datetime.fromtimestamp(NOW - age_min * 60, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "properties": {
            "station": f"{BASE}/stations/{station}",
            "timestamp": ts,
            "textDescription": "Clear",
            "temperature": {"value": temp_c},
        }
    }


def _url(station: str) -> str:
    return f"{BASE}/stations/{station}/observations/latest"


POINT_NEW = {"station_url": _url("KAAA"), "station_ids": ["KAAA", "KBBB", "KCCC", "KDDD"]}
POINT_OLD = {"station_url": _url("KAAA")}


class NwsStationFallbackTests(unittest.TestCase):
    def setUp(self):
        self._cache = wc._cache
        wc._cache = wc.HybridTTLCache(db_path=":memory:")
        self.addCleanup(self._restore)

    def _restore(self):
        wc._cache = self._cache

    def _run(self, point, responses):
        calls: list[str] = []

        async def fake_get(user_agent, url, retries=3):
            calls.append(url)
            r = responses[url]
            if isinstance(r, Exception):
                raise r
            return r

        async def fake_point(lat, lon, ua):
            return point

        async def scenario():
            with patch.object(wc, "_get", fake_get), patch.object(wc, "_resolve_point", fake_point), \
                    patch.object(wc.time, "time", return_value=NOW):
                return await wc.get_current(40.0, -90.0, "test-agent")

        return asyncio.run(scenario()), calls

    def test_fresh_nearest_makes_one_fetch(self):
        res, calls = self._run(POINT_NEW, {_url("KAAA"): _obs("KAAA", 10)})
        self.assertEqual(calls, [_url("KAAA")])
        self.assertEqual(res["station"], "KAAA")
        self.assertNotIn("station_fallback", res)
        self.assertNotIn("nearest_station_id", res)

    def test_stale_nearest_uses_fresh_second(self):
        res, calls = self._run(POINT_NEW, {_url("KAAA"): _obs("KAAA", 60), _url("KBBB"): _obs("KBBB", 5)})
        self.assertEqual(calls, [_url("KAAA"), _url("KBBB")])
        self.assertEqual(res["station"], "KBBB")
        self.assertTrue(res["station_fallback"])
        self.assertEqual(res["nearest_station_id"], "KAAA")

    def test_all_stale_returns_nearest(self):
        res, calls = self._run(POINT_NEW, {u: _obs(s, 90) for s, u in ((s, _url(s)) for s in ("KAAA", "KBBB", "KCCC"))})
        self.assertEqual(len(calls), 3)  # nearest + at most 2 extras
        self.assertEqual(res["station"], "KAAA")
        self.assertNotIn("station_fallback", res)

    def test_failing_fallback_station_skipped(self):
        res, calls = self._run(POINT_NEW, {
            _url("KAAA"): _obs("KAAA", 60),
            _url("KBBB"): RuntimeError("boom"),
            _url("KCCC"): _obs("KCCC", 3),
        })
        self.assertEqual(calls, [_url("KAAA"), _url("KBBB"), _url("KCCC")])
        self.assertEqual(res["station"], "KCCC")
        self.assertEqual(res["nearest_station_id"], "KAAA")

    def test_old_cached_point_shape_without_list(self):
        res, calls = self._run(POINT_OLD, {_url("KAAA"): _obs("KAAA", 120)})
        self.assertEqual(calls, [_url("KAAA")])
        self.assertEqual(res["station"], "KAAA")
        self.assertNotIn("station_fallback", res)

    def test_null_temperature_is_stale(self):
        res, _ = self._run(POINT_NEW, {_url("KAAA"): _obs("KAAA", 5, temp_c=None), _url("KBBB"): _obs("KBBB", 5)})
        self.assertEqual(res["station"], "KBBB")
        self.assertTrue(res["station_fallback"])

    def test_missing_timestamp_is_stale(self):
        self.assertTrue(wc._nws_obs_is_stale(_obs("KAAA", None)))
        self.assertTrue(wc._nws_obs_is_stale({"properties": {"timestamp": "garbage", "temperature": {"value": 1}}}))

    def test_resolve_point_keeps_four_nearest(self):
        feats = {"features": [{"properties": {"stationIdentifier": f"K{c}{c}{c}"}} for c in "ABCDEF"]}
        pt = {"properties": {"forecast": "f", "forecastHourly": "h", "observationStations": "s",
                             "gridId": "XXX", "gridX": 1, "gridY": 2}}

        async def fake_get(ua, url, retries=3):
            return feats if url == "s" else {"properties": pt["properties"]}

        async def scenario():
            with patch.object(wc, "_get", fake_get):
                return await wc._resolve_point(40.0, -90.0, "ua")

        res = asyncio.run(scenario())
        self.assertEqual(res["station_ids"], ["KAAA", "KBBB", "KCCC", "KDDD"])
        self.assertEqual(res["station_url"], _url("KAAA"))


if __name__ == "__main__":
    unittest.main()
