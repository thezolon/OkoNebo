"""Forecast and hourly use the same hedged provider selection as current conditions.

They used to be sequential if-chains, so a slow or failing primary (retries
included) delayed the whole response and the server-side deadline never applied.
"""

import asyncio
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import main

LAT, LON = 40.0, -90.0

# endpoint -> (api function name, then the getter for nws, weatherapi, tomorrow, visualcrossing)
CASES = {
    "forecast": ("api_forecast", "get_forecast", "get_weatherapi_forecast", "get_tomorrow_forecast", "get_visualcrossing_forecast"),
    "hourly": ("api_hourly", "get_hourly", "get_weatherapi_hourly", "get_tomorrow_hourly", "get_visualcrossing_hourly"),
}
ORDER = ["nws", "weatherapi", "tomorrow", "visualcrossing"]


def _providers(**enabled: bool) -> dict:
    return {pid: {"enabled": enabled.get(pid, False)} for pid in [*ORDER, "meteomatics"]}


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._saved = (main.PROVIDERS, main.PROVIDER_HEDGE_DELAY_SEC, main.PROVIDER_DEADLINE_SEC)
        main.PROVIDER_HEDGE_DELAY_SEC = 0.05
        main.PROVIDER_DEADLINE_SEC = 1.0
        main.PROVIDERS = _providers(nws=True, weatherapi=True, tomorrow=True, visualcrossing=True)

    def tearDown(self):
        main.PROVIDERS, main.PROVIDER_HEDGE_DELAY_SEC, main.PROVIDER_DEADLINE_SEC = self._saved

    def patch_providers(self, endpoint: str, key_for=lambda pid: "k", **by_provider):
        """Patch every provider getter for *endpoint*; returns the mocks by provider id."""
        stack = ExitStack()
        self.addCleanup(stack.close)
        mocks = {}
        for pid, name in zip(ORDER, CASES[endpoint][1:]):
            mocks[pid] = by_provider.get(pid) or AsyncMock(return_value=[{"from": pid}])
            stack.enter_context(patch(f"app.main.wc.{name}", new=mocks[pid]))
        stack.enter_context(patch("app.main._provider_api_key", side_effect=key_for))
        return mocks

    async def call(self, endpoint: str):
        return await getattr(main, CASES[endpoint][0])()


async def _hang(*_a, **_k):
    await asyncio.sleep(30)


class HedgedEndpointTests(_Base):
    async def test_fast_primary_wins_and_no_secondary_is_called(self):
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                mocks = self.patch_providers(endpoint)
                payload = await self.call(endpoint)
                self.assertEqual(payload[0]["source"], "nws")
                mocks["nws"].assert_awaited_once()
                for pid in ORDER[1:]:
                    mocks[pid].assert_not_called()

    async def test_failing_primary_returns_secondary_with_its_source(self):
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                self.patch_providers(endpoint, nws=AsyncMock(side_effect=RuntimeError("nws down")))
                payload = await self.call(endpoint)
                self.assertEqual(payload[0]["source"], "weatherapi")

    async def test_hanging_primary_is_hedged_well_before_the_deadline(self):
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                self.patch_providers(endpoint, nws=_hang)
                started = asyncio.get_running_loop().time()
                payload = await self.call(endpoint)
                elapsed = asyncio.get_running_loop().time() - started
                self.assertEqual(payload[0]["source"], "weatherapi")
                self.assertLess(elapsed, main.PROVIDER_DEADLINE_SEC / 2)

    async def test_all_failing_lists_each_provider_error(self):
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                fails = {pid: AsyncMock(side_effect=RuntimeError(f"{pid} broke")) for pid in ORDER}
                self.patch_providers(endpoint, **fails)
                with self.assertRaises(HTTPException) as ctx:
                    await self.call(endpoint)
                self.assertEqual(ctx.exception.status_code, 502)
                detail = ctx.exception.detail
                self.assertEqual(sorted(detail["attempted"]), sorted(ORDER))
                for pid in ORDER:
                    self.assertIn(f"{pid} broke", detail["errors"][pid])

    async def test_deadline_expiry_is_a_clean_502(self):
        main.PROVIDER_DEADLINE_SEC = 0.2
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                self.patch_providers(endpoint, **{pid: _hang for pid in ORDER})
                with self.assertRaises(HTTPException) as ctx:
                    await self.call(endpoint)
                self.assertEqual(ctx.exception.status_code, 502)

    async def test_disabled_provider_and_missing_key_are_never_called(self):
        main.PROVIDERS = _providers(nws=False, weatherapi=True, tomorrow=True, visualcrossing=False)
        for endpoint in CASES:
            with self.subTest(endpoint=endpoint):
                mocks = self.patch_providers(endpoint, key_for=lambda pid: "" if pid == "weatherapi" else "k")
                payload = await self.call(endpoint)
                self.assertEqual(payload[0]["source"], "tomorrow")
                for pid in ("nws", "weatherapi", "visualcrossing"):
                    mocks[pid].assert_not_called()


class ProviderCandidatesTests(_Base):
    def ids(self, capability: str) -> list[str]:
        return [pid for pid, _ in main._provider_candidates(capability, LAT, LON)]  # type: ignore[arg-type]

    def test_order_per_capability(self):
        main.PROVIDERS = _providers(nws=True, weatherapi=True, tomorrow=True, visualcrossing=True, meteomatics=True)
        with patch("app.main._provider_api_key", return_value="user:pass"):
            self.assertEqual(self.ids("current"), ["nws", "weatherapi", "tomorrow", "visualcrossing", "meteomatics"])
            self.assertEqual(self.ids("forecast"), ORDER)
            self.assertEqual(self.ids("hourly"), ORDER)

    def test_disabled_and_keyless_are_excluded(self):
        main.PROVIDERS = _providers(nws=True, weatherapi=True, tomorrow=False, visualcrossing=True)
        with patch("app.main._provider_api_key", side_effect=lambda pid: "" if pid == "visualcrossing" else "k"):
            for cap in ("current", "forecast", "hourly"):
                self.assertEqual(self.ids(cap), ["nws", "weatherapi"])

    def test_meteomatics_needs_user_password_key_and_only_serves_current(self):
        main.PROVIDERS = _providers(meteomatics=True)
        with patch("app.main._provider_api_key", return_value="nocolon"):
            self.assertEqual(self.ids("current"), [])
        with patch("app.main._provider_api_key", return_value="u:p"):
            self.assertEqual(self.ids("current"), ["meteomatics"])
            self.assertEqual(self.ids("forecast"), [])
            self.assertEqual(self.ids("hourly"), [])

    async def test_fetchers_call_the_right_getter_with_coordinates(self):
        main.PROVIDERS = _providers(nws=True, weatherapi=True)
        with (
            patch("app.main._provider_api_key", return_value="k"),
            patch("app.main.wc.get_forecast", new=AsyncMock(return_value=[])) as nws,
            patch("app.main.wc.get_weatherapi_forecast", new=AsyncMock(return_value=[])) as wapi,
        ):
            for _, fetch in main._provider_candidates("forecast", LAT, LON):
                await fetch()
        nws.assert_awaited_once_with(LAT, LON, main.USER_AGENT)
        wapi.assert_awaited_once_with(LAT, LON, "k")


if __name__ == "__main__":
    unittest.main()
