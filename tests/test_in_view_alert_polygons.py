"""In-view alerts must include every warning polygon on the map.

The in-view lookup used to ask the NWS about five points (the map's centre and
corners). A storm-based warning is a small polygon and routinely sits between
them, so a Severe Thunderstorm Warning in the middle of the map was not listed.
"""

import unittest
from unittest.mock import AsyncMock, patch

from app import main
from app import weather_client as wc


def _feature(alert_id: str, event: str, ring: list[list[float]] | None) -> dict:
    return {
        "id": alert_id,
        "geometry": {"type": "Polygon", "coordinates": [ring]} if ring else None,
        "properties": {
            "event": event,
            "severity": "Severe",
            "urgency": "Immediate",
            "certainty": "Observed",
            "sent": "2026-01-01T00:00:00+00:00",
            "effective": "2026-01-01T00:00:00+00:00",
            "areaDesc": "Example County",
        },
    }


# A small box well inside the view (40..42 N, -92..-88 E), away from centre and corners.
SMALL_RING = [[-91.2, 40.4], [-91.0, 40.4], [-91.0, 40.6], [-91.2, 40.6], [-91.2, 40.4]]
FAR_RING = [[-80.2, 30.4], [-80.0, 30.4], [-80.0, 30.6], [-80.2, 30.6], [-80.2, 30.4]]


class GeometryTests(unittest.TestCase):
    def test_bounds_of_polygon_and_multipolygon(self):
        self.assertEqual(
            wc._geometry_bounds({"type": "Polygon", "coordinates": [SMALL_RING]}),
            (40.4, -91.2, 40.6, -91.0),
        )
        multi = {"type": "MultiPolygon", "coordinates": [[SMALL_RING], [FAR_RING]]}
        self.assertEqual(wc._geometry_bounds(multi), (30.4, -91.2, 40.6, -80.0))

    def test_bounds_of_missing_or_malformed_geometry(self):
        for geometry in (None, {}, {"type": "Polygon", "coordinates": []}, {"coordinates": "x"}, "nope"):
            self.assertIsNone(wc._geometry_bounds(geometry))

    def test_overlap(self):
        inside = {"geometry": {"type": "Polygon", "coordinates": [SMALL_RING]}}
        self.assertTrue(wc.alert_overlaps_bbox(inside, 40.0, -92.0, 42.0, -88.0))
        self.assertFalse(wc.alert_overlaps_bbox(inside, 43.0, -92.0, 44.0, -88.0))
        # Straddling the edge still counts as in view.
        self.assertTrue(wc.alert_overlaps_bbox(inside, 40.5, -91.1, 42.0, -88.0))
        self.assertFalse(wc.alert_overlaps_bbox({"geometry": None}, 40.0, -92.0, 42.0, -88.0))


class PolygonFeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        wc.reset_runtime_telemetry()
        self._real_cache = wc._cache
        wc._cache = wc.HybridTTLCache(db_path=":memory:")
        self.addCleanup(self._restore)

    def _restore(self):
        for task in list(wc._BACKGROUND_REFRESH_TASKS):
            task.cancel()
        wc._BACKGROUND_REFRESH_TASKS.clear()
        wc._cache = self._real_cache
        wc.reset_runtime_telemetry()

    async def test_keeps_only_alerts_with_a_polygon_and_survives_a_malformed_one(self):
        feed = {
            "features": [
                _feature("w1", "Severe Thunderstorm Warning", SMALL_RING),
                _feature("z1", "Flood Watch", None),
                {"id": "bad", "geometry": {"type": "Polygon", "coordinates": [SMALL_RING]}, "properties": {}},
                _feature("w2", "Tornado Warning", FAR_RING),
            ]
        }
        with patch("app.weather_client._get", new=AsyncMock(return_value=feed)) as upstream:
            polygons = await wc.get_alert_polygons("test-agent")
            in_view = await wc.get_alerts_in_bbox(40.0, -92.0, 42.0, -88.0, "test-agent")
        self.assertEqual([a["id"] for a in polygons], ["w1", "w2"])
        self.assertEqual([a["id"] for a in in_view], ["w1"])
        self.assertEqual(upstream.await_count, 1)  # the second read came from cache


class InViewRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_warning_between_the_sample_points_is_listed(self):
        warning = wc._normalize_alert_feature(_feature("w1", "Severe Thunderstorm Warning", SMALL_RING))
        with (
            patch("app.main.wc.get_alerts", new=AsyncMock(return_value=[])),
            patch("app.main.wc.get_alerts_in_bbox", new=AsyncMock(return_value=[warning])) as area,
        ):
            result = await main.api_alerts(min_lat=40.0, min_lon=-92.0, max_lat=42.0, max_lon=-88.0)
        self.assertEqual([a["id"] for a in result], ["w1"])
        self.assertEqual(result[0]["monitored_locations"], ["Viewport Area"])
        area.assert_awaited_once()

    async def test_alert_found_both_ways_is_listed_once(self):
        warning = wc._normalize_alert_feature(_feature("w1", "Severe Thunderstorm Warning", SMALL_RING))
        watch = wc._normalize_alert_feature(_feature("z1", "Flood Watch", None))
        with (
            patch("app.main.wc.get_alerts", new=AsyncMock(return_value=[warning, watch])),
            patch("app.main.wc.get_alerts_in_bbox", new=AsyncMock(return_value=[warning])),
        ):
            result = await main.api_alerts(min_lat=40.0, min_lon=-92.0, max_lat=42.0, max_lon=-88.0)
        self.assertEqual(sorted(a["id"] for a in result), ["w1", "z1"])
        for alert in result:
            self.assertTrue(all(str(name).startswith("Viewport") for name in alert["monitored_locations"]))

    async def test_area_read_failure_falls_back_to_the_sample_points(self):
        watch = wc._normalize_alert_feature(_feature("z1", "Flood Watch", None))
        with (
            patch("app.main.wc.get_alerts", new=AsyncMock(return_value=[watch])),
            patch("app.main.wc.get_alerts_in_bbox", new=AsyncMock(side_effect=RuntimeError("upstream down"))),
        ):
            result = await main.api_alerts(min_lat=40.0, min_lon=-92.0, max_lat=42.0, max_lon=-88.0)
        self.assertEqual([a["id"] for a in result], ["z1"])


if __name__ == "__main__":
    unittest.main()
