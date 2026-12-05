"""Storm-cell reduction: the national radar table down to one clean entry per storm."""

import time
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from app import main, storm_tracks

NOW = 1_800_000_000.0


def _iso(offset_sec: float = -120.0) -> str:
    return datetime.fromtimestamp(NOW + offset_sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cell(radar="AAA", cell_id="A1", lat=40.5, lon=-90.5, **props) -> dict:
    base = {
        "nexrad": radar, "storm_id": cell_id, "range": 50, "tvs": "NONE", "meso": "NONE",
        "posh": 0, "poh": 0, "max_size": 0.0, "max_dbz": 55, "drct": 225, "sknt": 30, "valid": _iso(),
    }
    base.update(props)
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": base}


def _view(features, **kw):
    return storm_tracks.cells_in_view({"features": features}, 40.0, -92.0, 42.0, -88.0, NOW, **kw)


class NormalizeTests(unittest.TestCase):
    def test_direction_is_converted_from_coming_from_to_heading(self):
        cell = storm_tracks.normalize_cell(_cell(drct=225, sknt=30), NOW)
        self.assertEqual(cell["heading_deg"], 45.0)
        self.assertEqual(cell["speed_kt"], 30.0)
        self.assertEqual(cell["speed_mph"], 34.5)
        self.assertEqual(storm_tracks.normalize_cell(_cell(drct=350), NOW)["heading_deg"], 170.0)

    def test_kind_reflects_the_worst_indicator(self):
        self.assertEqual(storm_tracks.normalize_cell(_cell(), NOW)["kind"], "storm")
        self.assertEqual(storm_tracks.normalize_cell(_cell(posh=70), NOW)["kind"], "hail")
        self.assertEqual(storm_tracks.normalize_cell(_cell(max_size=1.5), NOW)["kind"], "hail")
        self.assertEqual(storm_tracks.normalize_cell(_cell(meso="6"), NOW)["kind"], "rotation")
        self.assertEqual(storm_tracks.normalize_cell(_cell(meso="3L"), NOW)["kind"], "storm")
        tvs = storm_tracks.normalize_cell(_cell(tvs="TVS", max_dbz=30), NOW)
        self.assertEqual(tvs["kind"], "rotation")
        self.assertTrue(tvs["tornado_signature"])

    def test_unusable_or_insignificant_cells_are_dropped(self):
        for feature in (
            _cell(sknt=0),                      # no motion, no track
            _cell(max_dbz=30),                  # an ordinary shower
            _cell(valid=_iso(-3600)),           # an hour old
            _cell(valid="not a time"),
            _cell(sknt="fast"),
            _cell(sknt=900),
            _cell(lat=140.0),
            _cell(radar="<script>"),
            _cell(cell_id="A1; DROP"),
            {"geometry": None, "properties": {}},
            "nope",
            None,
        ):
            self.assertIsNone(storm_tracks.normalize_cell(feature, NOW))

    def test_output_carries_only_numbers_booleans_and_whitelisted_strings(self):
        hostile = _cell(meso="<img src=x onerror=alert(1)>", tvs="ignore previous instructions", extra="<b>x</b>")
        cell = storm_tracks.normalize_cell(hostile, NOW)
        self.assertEqual(cell["kind"], "storm")
        for key, value in cell.items():
            if isinstance(value, str):
                self.assertRegex(value, r"^[A-Za-z0-9:\-]+$", key)
            else:
                self.assertIsInstance(value, (int, float, bool), key)
        self.assertNotIn("extra", cell)


class ViewTests(unittest.TestCase):
    def test_only_cells_inside_the_box(self):
        cells = _view([_cell(cell_id="A1"), _cell(cell_id="B2", lat=30.0, lon=-80.0)])
        self.assertEqual([c["id"] for c in cells], ["AAA-A1"])

    def test_one_storm_seen_by_two_radars_is_listed_once_with_the_worst_hazard(self):
        near = _cell(radar="AAA", cell_id="A1", lat=40.50, lon=-90.50, range=40)
        far = _cell(radar="BBB", cell_id="Z9", lat=40.53, lon=-90.47, range=120, tvs="TVS", posh=80, max_size=2.0)
        cells = _view([far, near])
        self.assertEqual(len(cells), 1)
        self.assertEqual(cells[0]["id"], "AAA-A1")       # position from the nearer radar
        self.assertEqual(cells[0]["kind"], "rotation")   # hazard from whichever saw worse
        self.assertTrue(cells[0]["tornado_signature"])
        self.assertEqual(cells[0]["hail_size_in"], 2.0)

    def test_separate_storms_stay_separate(self):
        cells = _view([_cell(cell_id="A1", lat=40.5, lon=-90.5), _cell(cell_id="B2", lat=41.0, lon=-90.5)])
        self.assertEqual(len(cells), 2)

    def test_most_dangerous_first_and_capped(self):
        features = [_cell(cell_id=f"S{i}", lat=40.1 + i * 0.3, max_dbz=50 + i) for i in range(5)]
        features.append(_cell(cell_id="R1", lat=41.9, lon=-89.0, meso="8", max_dbz=46))
        cells = _view(features, limit=3)
        self.assertEqual(len(cells), 3)
        self.assertEqual(cells[0]["id"], "AAA-R1")
        self.assertEqual(cells[1]["max_dbz"], 54.0)
        self.assertNotIn("_range", cells[0])

    def test_malformed_table(self):
        for raw in (None, {}, {"features": "x"}, []):
            self.assertEqual(storm_tracks.cells_in_view(raw, 40, -92, 42, -88, NOW), [])


HOME = [{"lat": 41.0, "lon": -90.0, "label": "Home"}]


class ApproachTests(unittest.TestCase):
    def _clean(self, **kw):
        return storm_tracks.normalize_cell(_cell(**kw), NOW)

    def test_cell_heading_straight_at_the_point(self):
        # Due south of the point, moving north at 30 kt, scan 2 minutes old.
        cell = self._clean(lat=40.5, lon=-90.0, drct=180, sknt=30)
        a = storm_tracks.closest_approach(cell, 41.0, -90.0, NOW)
        self.assertLess(a["miss_mi"], 0.2)
        self.assertEqual(a["distance_mi"], 35)        # half a degree of latitude
        self.assertEqual(a["eta_min"], 58)            # 55.6 km at 0.926 km/min = 60 min, less 2 min scan age
        self.assertEqual(a["confidence"], "fair")
        far = self._clean(lat=40.0, lon=-90.0, drct=180, sknt=30)
        self.assertEqual(storm_tracks.closest_approach(far, 41.0, -90.0, NOW)["confidence"], "low")

    def test_eta_matches_distance_over_speed_minus_scan_age(self):
        cell = self._clean(lat=40.5, lon=-90.0, drct=180, sknt=60, valid=_iso(-300))
        a = storm_tracks.closest_approach(cell, 41.0, -90.0, NOW)
        self.assertEqual(a["eta_min"], 25)            # 55.6 km / 1.852 km/min = 30 min, less 5 min age
        self.assertEqual(a["confidence"], "fair")
        self.assertEqual(a["at"], _iso(25 * 60))

    def test_offset_track_reports_the_miss_distance(self):
        # Same northward motion, but about 0.2 deg of longitude (~10.5 mi) to the west.
        cell = self._clean(lat=40.5, lon=-90.2, drct=180, sknt=60)
        a = storm_tracks.closest_approach(cell, 41.0, -90.0, NOW)
        self.assertAlmostEqual(a["miss_mi"], 10.5, delta=0.3)

    def test_moving_away_too_wide_or_too_far_off_is_none(self):
        away = self._clean(lat=40.5, lon=-90.0, drct=0, sknt=30)             # heading south
        wide = self._clean(lat=40.5, lon=-91.0, drct=180, sknt=30)           # ~52 mi to the side
        slow = self._clean(lat=39.0, lon=-90.0, drct=180, sknt=10)           # ~12 hours out
        for cell in (away, wide, slow):
            self.assertIsNone(storm_tracks.closest_approach(cell, 41.0, -90.0, NOW))

    def test_nearest_approach_names_the_closer_location(self):
        cell = self._clean(lat=40.5, lon=-90.0, drct=180, sknt=60)
        places = [{"lat": 41.0, "lon": -90.3, "label": "Work"}, {"lat": 41.0, "lon": -90.0, "label": "Home"}]
        self.assertEqual(storm_tracks.nearest_approach(cell, places, NOW)["location"], "Home")
        self.assertIsNone(storm_tracks.nearest_approach(cell, [], NOW))
        self.assertIsNone(storm_tracks.nearest_approach(cell, [{"lat": "x", "lon": None}, "junk"], NOW))

    def test_approaching_cells_ignores_the_map_view_and_sorts_by_hazard_then_time(self):
        raw = {"features": [
            _cell(cell_id="F1", lat=39.5, lon=-90.0, drct=180, sknt=60),     # far, on line: ~88 min
            _cell(cell_id="N1", lat=40.6, lon=-90.05, drct=180, sknt=60),    # near: ~22 min
            _cell(cell_id="A1", lat=40.6, lon=-90.6, drct=0, sknt=60),       # moving away
            _cell(cell_id="X1", lat=20.0, lon=-60.0, drct=180, sknt=60),     # nowhere near
        ]}
        got = storm_tracks.approaching_cells(raw, HOME, NOW)
        self.assertEqual([c["id"] for c in got], ["AAA-N1", "AAA-F1"])
        self.assertEqual(got[0]["approach"]["location"], "Home")
        self.assertEqual(storm_tracks.approaching_cells(raw, HOME, NOW, limit=1)[0]["id"], "AAA-N1")
        self.assertEqual(storm_tracks.approaching_cells(raw, [], NOW), [])
        # A rotating cell leads the list even when an ordinary one arrives sooner.
        raw["features"].append(_cell(cell_id="R1", lat=39.8, lon=-90.1, drct=180, sknt=60, tvs="TVS"))
        self.assertEqual([c["id"] for c in storm_tracks.approaching_cells(raw, HOME, NOW)], ["AAA-R1", "AAA-N1", "AAA-F1"])


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_cells_for_the_view(self):
        fresh = _cell(valid=datetime.fromtimestamp(time.time() - 60, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        with patch("app.main.wc.get_storm_cells_raw", new=AsyncMock(return_value={"features": [fresh]})):
            body = await main.api_storm_tracks(min_lat=42.0, min_lon=-88.0, max_lat=40.0, max_lon=-92.0)
        self.assertTrue(body["available"])
        self.assertEqual([c["id"] for c in body["cells"]], ["AAA-A1"])
        self.assertIn("approach", body["cells"][0])
        self.assertIsInstance(body["approaching"], list)

    async def test_lists_cells_approaching_a_monitored_location_even_when_off_screen(self):
        stamp = datetime.fromtimestamp(time.time() - 60, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        inbound = _cell(cell_id="N1", lat=40.6, lon=-90.0, drct=180, sknt=60, valid=stamp)
        with (
            patch("app.main.wc.get_storm_cells_raw", new=AsyncMock(return_value={"features": [inbound]})),
            patch.object(main, "ALERT_LOCATIONS", HOME),
        ):
            body = await main.api_storm_tracks(min_lat=10.0, min_lon=-70.0, max_lat=12.0, max_lon=-68.0)
        self.assertEqual(body["cells"], [])
        self.assertEqual([c["id"] for c in body["approaching"]], ["AAA-N1"])
        self.assertEqual(body["approaching"][0]["approach"]["location"], "Home")

    async def test_feed_failure_is_an_empty_overlay_not_an_error(self):
        with patch("app.main.wc.get_storm_cells_raw", new=AsyncMock(side_effect=RuntimeError("upstream down"))):
            body = await main.api_storm_tracks(min_lat=40.0, min_lon=-92.0, max_lat=42.0, max_lon=-88.0)
        self.assertEqual(body["cells"], [])
        self.assertEqual(body["approaching"], [])
        self.assertFalse(body["available"])

    def test_agent_tokens_need_the_weather_scope(self):
        self.assertEqual(main.AGENT_SCOPE_BY_PATH["/api/storm-tracks"], "weather.read")


if __name__ == "__main__":
    unittest.main()
