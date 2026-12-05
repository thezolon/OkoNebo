"""METAR bbox formatting, nearest-station choice, and error hygiene."""

import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import main
from app import weather_client as wc


def _feature(lon, lat, station):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"id": station},
    }


class MetarBboxTests(unittest.TestCase):
    def test_bbox_is_rounded_to_two_decimals(self):
        self.assertEqual(wc._metar_bbox(40.1234567, -90.7654321), "38.62,-92.27,41.62,-89.27")

    def test_bbox_order_is_lat_lon_lat_lon(self):
        self.assertEqual(wc._metar_bbox(40.0, -90.0), "38.50,-91.50,41.50,-88.50")


class NearestMetarFeatureTests(unittest.TestCase):
    def test_picks_nearest_not_first(self):
        far = _feature(-89.0, 41.0, "FAR")
        near = _feature(-90.1, 40.1, "NEAR")
        self.assertIs(wc._nearest_metar_feature([far, near], 40.0, -90.0), near)

    def test_skips_features_without_geometry(self):
        bad = {"type": "Feature", "geometry": None, "properties": {}}
        broken = {"geometry": {"coordinates": ["x", "y"]}}
        good = _feature(-90.2, 40.2, "OK")
        self.assertIs(wc._nearest_metar_feature([bad, broken, good], 40.0, -90.0), good)

    def test_falls_back_to_first_without_any_geometry(self):
        a = {"properties": {}}
        b = {"properties": {}}
        self.assertIs(wc._nearest_metar_feature([a, b], 40.0, -90.0), a)


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class _FakeClient:
    calls: list = []
    data: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None):
        _FakeClient.calls.append(params)
        return _FakeResponse(_FakeClient.data)


async def _run_producer(key, cache_type, ttl, producer):
    return await producer()


class MetarFetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_uses_rounded_bbox_and_nearest_station(self):
        _FakeClient.calls = []
        _FakeClient.data = {"features": [_feature(-89.0, 41.0, "FAR"), _feature(-90.1, 40.1, "NEAR")]}
        with (
            patch.object(wc.httpx, "AsyncClient", _FakeClient),
            patch.object(wc, "_get_or_refresh_shared", _run_producer),
            patch.object(wc, "_normalize_metar", side_effect=lambda f: f),
        ):
            result = await wc.get_aviationweather_metar(40.0000001, -90.0000001)
        self.assertEqual(result["properties"]["id"], "NEAR")
        self.assertEqual(_FakeClient.calls[0]["bbox"], "38.50,-91.50,41.50,-88.50")


class ApiMetarErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_502_detail_does_not_leak_upstream_url(self):
        url = "https://upstream.example/api/data/metar?bbox=38.5,-91.5,41.5,-88.5"
        with (
            patch.dict(main.PROVIDERS, {"aviationweather": {"enabled": True}}),
            patch(
                "app.main.wc.get_aviationweather_metar",
                new=AsyncMock(side_effect=RuntimeError(f"400 for url '{url}'")),
            ),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await main.api_metar()
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertNotIn("http", str(ctx.exception.detail))
        self.assertNotIn("bbox", str(ctx.exception.detail))


if __name__ == "__main__":
    unittest.main()
