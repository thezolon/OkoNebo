import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main


class DebugLocationRedactionTests(unittest.TestCase):
    def setUp(self):
        self._orig = {
            name: getattr(main, name)
            for name in ("AUTH_ENABLED", "AUTH_REQUIRE_VIEWER_LOGIN", "AUTH_TOKEN_SECRET", "LAT", "LON", "LABEL")
        }
        main.AUTH_TOKEN_SECRET = "debug-redaction-secret"
        main.LAT = 40.0
        main.LON = -90.0
        main.LABEL = "Home"
        main.AUTH_REQUIRE_VIEWER_LOGIN = False
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for name, value in self._orig.items():
            setattr(main, name, value)

    def _get(self, token=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.get("/api/debug", headers=headers)

    def test_auth_disabled_returns_coordinates(self):
        main.AUTH_ENABLED = False
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        loc = resp.json()["location"]
        self.assertEqual((loc["lat"], loc["lon"], loc["label"]), (40.0, -90.0, "Home"))
        self.assertNotIn("location_redacted", loc)

    def test_admin_sees_coordinates(self):
        main.AUTH_ENABLED = True
        resp = self._get(main._make_token("root", "admin"))
        self.assertEqual(resp.status_code, 200)
        loc = resp.json()["location"]
        self.assertEqual((loc["lat"], loc["lon"], loc["label"]), (40.0, -90.0, "Home"))

    def test_viewer_gets_redacted_location(self):
        main.AUTH_ENABLED = True
        resp = self._get(main._make_token("someone", "viewer"))
        self.assertEqual(resp.status_code, 200)
        loc = resp.json()["location"]
        self.assertIsNone(loc["lat"])
        self.assertIsNone(loc["lon"])
        self.assertIsNone(loc["label"])
        self.assertTrue(loc["location_redacted"])

    def test_unauthenticated_gets_redacted_location(self):
        main.AUTH_ENABLED = True
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        loc = resp.json()["location"]
        self.assertIsNone(loc["lat"])
        self.assertTrue(loc["location_redacted"])

    def test_agent_token_gets_redacted_location(self):
        main.AUTH_ENABLED = True
        token = main._make_token("bot", "agent", scopes=["debug.read"], token_type="agent")
        resp = self._get(token)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["location"]["location_redacted"])

    def test_other_fields_unchanged_for_viewer(self):
        main.AUTH_ENABLED = True
        with patch("app.main.time.time", return_value=1_700_000_000.0):
            admin = self._get(main._make_token("root", "admin")).json()
            viewer = self._get(main._make_token("someone", "viewer")).json()
        self.assertEqual(admin["location"]["timezone"], viewer["location"]["timezone"])
        admin.pop("location")
        viewer.pop("location")
        self.assertEqual(admin, viewer)
        self.assertIn("observability", viewer)
        self.assertIn("integrations", viewer)


if __name__ == "__main__":
    unittest.main()
