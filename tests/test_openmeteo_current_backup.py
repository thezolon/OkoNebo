"""Open-Meteo as a keyless backup for current conditions.

NWS can answer with a partial report (no temperature) or a very old one. Only
then does the dashboard ask Open-Meteo, and it labels the result as an estimate.
"""

import asyncio
import time
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from app import main
from app import weather_client as wc

LAT, LON = 40.7128, -74.0060


def _iso_ago(seconds: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


RAW = {
    "current": {
        "time": "2030-01-01T12:30",
        "temperature_2m": 59.1,
        "relative_humidity_2m": 75,
        "apparent_temperature": 54.0,
        "dew_point_2m": 51.1,
        "weather_code": 3,
        "wind_speed_10m": 12.7,
        "wind_direction_10m": 344,
        "wind_gusts_10m": 27.3,
        "pressure_msl": 1016.4,
        "visibility": 23900.0,
        "cloud_cover": 100,
        "is_day": 0,
    }
}


class OpenMeteoCurrentFetcherTests(unittest.TestCase):
    def setUp(self):
        self._cache = wc._cache
        wc._cache = wc.HybridTTLCache(db_path=":memory:")
        self.addCleanup(self._restore)

    def _restore(self):
        wc._cache = self._cache

    def _fetch(self, raw):
        calls: list[tuple[str, dict, str]] = []

        async def fake_get(url, params, upstream_name):
            calls.append((url, params, upstream_name))
            return raw

        with patch.object(wc, "_json_get_with_retry", fake_get):
            result = asyncio.run(wc.get_openmeteo_current(LAT, LON))
        return result, calls

    def test_maps_fields_and_converts_units(self):
        result, calls = self._fetch(RAW)
        self.assertEqual(len(calls), 1)
        url, params, name = calls[0]
        self.assertEqual(url, "https://api.open-meteo.com/v1/forecast")
        self.assertEqual(name, "openmeteo_current")
        self.assertEqual(params["temperature_unit"], "fahrenheit")
        self.assertEqual(params["wind_speed_unit"], "mph")
        self.assertEqual(params["timezone"], "UTC")
        self.assertIsNone(result["station"])
        self.assertIsNone(result["icon"])
        self.assertEqual(result["timestamp"], "2030-01-01T12:30:00+00:00")
        self.assertEqual(result["description"], "Overcast")
        self.assertEqual(result["temp_f"], 59.1)
        self.assertEqual(result["feels_like_f"], 54.0)
        self.assertEqual(result["dewpoint_f"], 51.1)
        self.assertEqual(result["humidity"], 75)
        self.assertEqual(result["wind_speed_mph"], 12.7)
        self.assertEqual(result["wind_direction"], 344)
        self.assertEqual(result["wind_gust_mph"], 27.3)
        self.assertEqual(result["pressure_inhg"], 30.01)
        self.assertEqual(result["visibility_miles"], 14.9)
        self.assertEqual(result["cloud_layers"], [])
        self.assertIs(result["estimated"], True)

    def test_same_keys_as_nws_current(self):
        result, _ = self._fetch(RAW)
        nws_keys = {
            "station", "timestamp", "description", "icon", "temp_f", "feels_like_f", "dewpoint_f",
            "humidity", "wind_speed_mph", "wind_direction", "wind_gust_mph", "pressure_inhg",
            "visibility_miles", "cloud_layers",
        }
        self.assertEqual(set(result) - {"estimated"}, nws_keys)

    def test_junk_numerics_become_none(self):
        raw = {"current": {
            "time": "not a time",
            "temperature_2m": 40.0,
            "relative_humidity_2m": "75",
            "apparent_temperature": True,
            "dew_point_2m": float("nan"),
            "weather_code": "3",
            "wind_speed_10m": None,
            "wind_direction_10m": [1],
            "wind_gusts_10m": {"x": 1},
            "pressure_msl": "high",
            "visibility": False,
        }}
        result, _ = self._fetch(raw)
        self.assertEqual(result["temp_f"], 40.0)
        for key in ("timestamp", "humidity", "feels_like_f", "dewpoint_f", "wind_speed_mph",
                    "wind_direction", "wind_gust_mph", "pressure_inhg", "visibility_miles"):
            self.assertIsNone(result[key], key)
        self.assertEqual(result["description"], "")

    def test_wmo_descriptions(self):
        for code, text in ((0, "Clear"), (45, "Fog"), (53, "Drizzle"), (65, "Rain"), (75, "Snow"),
                           (81, "Rain Showers"), (86, "Snow Showers"), (95, "Thunderstorm"),
                           (99, "Thunderstorm With Hail"), (1234, "")):
            self.assertEqual(wc._WMO_DESCRIPTIONS.get(code, ""), text, code)

    def test_missing_temperature_raises(self):
        for raw in ({"current": {"temperature_2m": None}}, {"current": {"temperature_2m": "55"}},
                    {"current": {}}, {"current": "x"}, {}):
            with self.subTest(raw=raw):
                wc._cache = wc.HybridTTLCache(db_path=":memory:")
                with self.assertRaises(RuntimeError):
                    self._fetch(raw)


class ObservationIsUsableTests(unittest.TestCase):
    def test_table(self):
        now = time.time()
        cases = [
            ("fresh", {"temp_f": 50.0, "timestamp": _iso_ago(600)}, True),
            ("zero degrees", {"temp_f": 0, "timestamp": _iso_ago(600)}, True),
            ("none temp", {"temp_f": None, "timestamp": _iso_ago(60)}, False),
            ("bool temp", {"temp_f": True, "timestamp": _iso_ago(60)}, False),
            ("string temp", {"temp_f": "50", "timestamp": _iso_ago(60)}, False),
            ("missing temp", {"timestamp": _iso_ago(60)}, False),
            ("three hours old", {"temp_f": 50.0, "timestamp": _iso_ago(3 * 3600)}, False),
            ("just inside two hours", {"temp_f": 50.0, "timestamp": _iso_ago(7100)}, True),
            ("no timestamp", {"temp_f": 50.0}, True),
            ("null timestamp", {"temp_f": 50.0, "timestamp": None}, True),
            ("unparseable timestamp", {"temp_f": 50.0, "timestamp": "yesterday"}, True),
            ("zone-less timestamp", {"temp_f": 50.0, "timestamp": "2001-01-01T00:00"}, True),
            ("Z suffix, old", {"temp_f": 50.0, "timestamp": "2001-01-01T00:00:00Z"}, False),
            ("not a dict", [1, 2], False),
            ("None", None, False),
        ]
        for name, payload, expected in cases:
            with self.subTest(name):
                self.assertIs(main._observation_is_usable(payload, now), expected)


class BackupSelectionTests(unittest.IsolatedAsyncioTestCase):
    """_current_payload_for_location: Open-Meteo only when the winner is unusable."""

    def setUp(self):
        providers = patch.dict(main.PROVIDERS, {"openmeteo": {"enabled": True}})
        providers.start()
        self.addCleanup(providers.stop)
        self.estimate = {"temp_f": 60.0, "estimated": True, "station": None, "timestamp": _iso_ago(300)}

    def _run(self, nws_payload, backup=None, backup_error=None):
        hedged = AsyncMock(return_value=nws_payload)
        if backup_error is not None:
            fetch = AsyncMock(side_effect=backup_error)
        else:
            fetch = AsyncMock(return_value=backup if backup is not None else dict(self.estimate))
        return hedged, fetch

    async def _call(self, hedged, fetch):
        with patch.object(main, "_hedged_provider_payload", hedged), \
                patch.object(main.wc, "get_openmeteo_current", fetch):
            return await main._current_payload_for_location(LAT, LON)

    async def test_backup_used_when_nws_has_no_temperature(self):
        nws = {"source": "nws", "temp_f": None, "timestamp": _iso_ago(60), "station": "KAAA"}
        hedged, fetch = self._run(nws)
        result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 1)
        self.assertEqual(result["source"], "openmeteo")
        self.assertIs(result["estimated"], True)
        self.assertEqual(result["temp_f"], 60.0)

    async def test_backup_used_when_nws_reading_is_three_hours_old(self):
        nws = {"source": "nws", "temp_f": 41.0, "timestamp": _iso_ago(3 * 3600), "station": "KAAA"}
        hedged, fetch = self._run(nws)
        result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 1)
        self.assertEqual(result["source"], "openmeteo")

    async def test_backup_not_called_when_nws_is_usable(self):
        nws = {"source": "nws", "temp_f": 41.0, "timestamp": _iso_ago(600), "station": "KAAA"}
        hedged, fetch = self._run(nws)
        result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 0)
        self.assertIs(result, nws)

    async def test_backup_failure_returns_original_payload(self):
        nws = {"source": "nws", "temp_f": None, "timestamp": _iso_ago(60), "station": "KAAA"}
        hedged, fetch = self._run(nws, backup_error=RuntimeError("upstream down"))
        result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 1)
        self.assertIs(result, nws)

    async def test_backup_timeout_returns_original_payload(self):
        nws = {"source": "nws", "temp_f": None, "station": "KAAA"}

        async def slow(lat, lon):
            await asyncio.sleep(5)

        hedged = AsyncMock(return_value=nws)
        with patch.object(main, "PROVIDER_DEADLINE_SEC", 0.05):
            with patch.object(main, "_hedged_provider_payload", hedged), \
                    patch.object(main.wc, "get_openmeteo_current", slow):
                result = await main._current_payload_for_location(LAT, LON)
        self.assertIs(result, nws)

    async def test_disabled_provider_is_never_called(self):
        nws = {"source": "nws", "temp_f": None, "timestamp": _iso_ago(60)}
        hedged, fetch = self._run(nws)
        with patch.dict(main.PROVIDERS, {"openmeteo": {"enabled": False}}):
            result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 0)
        self.assertIs(result, nws)

    async def test_estimate_answers_when_every_observed_provider_fails(self):
        from fastapi import HTTPException

        hedged = AsyncMock(side_effect=HTTPException(status_code=502, detail="none"))
        fetch = AsyncMock(return_value=dict(self.estimate))
        result = await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 1)
        self.assertTrue(result["estimated"])

    async def test_everything_failing_still_raises(self):
        from fastapi import HTTPException

        hedged = AsyncMock(side_effect=HTTPException(status_code=502, detail="none"))
        fetch = AsyncMock(side_effect=RuntimeError("upstream down"))
        with self.assertRaises(HTTPException):
            await self._call(hedged, fetch)

    async def test_disabled_backup_leaves_the_failure_alone(self):
        from fastapi import HTTPException

        hedged = AsyncMock(side_effect=HTTPException(status_code=502, detail="none"))
        fetch = AsyncMock()
        with patch.dict(main.PROVIDERS, {"openmeteo": {"enabled": False}}):
            with self.assertRaises(HTTPException):
                await self._call(hedged, fetch)
        self.assertEqual(fetch.await_count, 0)


class OpenMeteoRegistrationTests(unittest.TestCase):
    def test_registered_keyless_current_backup(self):
        self.assertIn("openmeteo", main.PROVIDER_IDS)
        self.assertEqual(main.PROVIDER_META["openmeteo"], {"requires_api_key": False, "default_enabled": True})
        self.assertEqual(main.PROVIDER_CAPABILITIES["openmeteo"], ["current"])
        # An estimate must never race a real observation, so it is not a hedged candidate.
        self.assertNotIn("openmeteo", main._CAPABILITY_PROVIDER_ORDER["current"])
        self.assertNotIn("openmeteo", main._CAPABILITY_PROVIDER_ORDER["forecast"])
        self.assertNotIn("openmeteo", main._CAPABILITY_PROVIDER_ORDER["hourly"])

    def test_never_a_hedged_candidate(self):
        with patch.dict(main.PROVIDERS, {"nws": {"enabled": True}, "openmeteo": {"enabled": True}}):
            ids = [pid for pid, _ in main._provider_candidates("current", LAT, LON)]
        self.assertNotIn("openmeteo", ids)

    def test_ttl_tables_know_the_cache_type(self):
        from app import cache_db

        source = Path(cache_db.__file__).read_text()
        self.assertEqual(source.count('"current_openmeteo": 600'), 3)


class ExistingInstallDefaultTests(unittest.TestCase):
    """Saved settings written before this provider existed must not leave it off."""

    class _FakeStore:
        def __init__(self, runtime):
            self._runtime = runtime

        def get_json(self, key, default=None):
            if key == "settings.runtime":
                return self._runtime
            return default

        def set_json(self, *args, **kwargs):
            pass

        def delete(self, *args, **kwargs):
            pass

    def test_missing_openmeteo_in_saved_settings_comes_out_enabled(self):
        saved = {"providers": {"nws": {"enabled": True}, "weatherapi": {"enabled": False}}}
        cfg = {
            "location": {"lat": 40.0, "lon": -90.0, "label": "Test"},
            "providers": {"nws": {"enabled": True}, "tomorrow": {"enabled": False}},
        }
        before = {name: getattr(main, name) for name in (
            "LAT", "LON", "LABEL", "TIMEZONE", "USER_AGENT", "OWM_KEY", "PWS_PROVIDER", "PWS_KEY",
            "PWS_STATIONS", "ALERT_LOCATIONS", "AUTH_ENABLED", "AUTH_REQUIRE_VIEWER_LOGIN", "AUTH_USERS",
            "AUTH_TOKEN_SECRET", "PROVIDERS", "FIRST_RUN_COMPLETE", "MAP_PROVIDER", "AGENT_TOKENS",
            "REVOKED_AGENT_TOKEN_IDS", "PROVIDER_PULL_CYCLES", "SECURE_STORE",
        )}

        def restore():
            for name, value in before.items():
                setattr(main, name, value)

        self.addCleanup(restore)
        main.SECURE_STORE = self._FakeStore({"providers": saved["providers"], "auth": {"users": []}})
        main._apply_config(cfg)
        self.assertTrue(main.PROVIDERS["openmeteo"]["enabled"])
        # Explicit choices are still honoured.
        self.assertTrue(main.PROVIDERS["nws"]["enabled"])
        self.assertFalse(main.PROVIDERS["weatherapi"]["enabled"])


if __name__ == "__main__":
    unittest.main()
