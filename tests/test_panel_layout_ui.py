#!/usr/bin/env python3
"""UI behavior tests for the dashboard's collapsible utility panels."""

from __future__ import annotations

import re
import unittest

from fastapi.testclient import TestClient

from app.main import app


class PanelLayoutUITests(unittest.TestCase):
    """Test panel layout controls in dashboard UI."""

    @classmethod
    def setUpClass(cls):
        """Create test client."""
        cls.client = TestClient(app)

    def test_dashboard_loads_with_panel_state(self):
        """Verify dashboard loads with collapsible panels initialized."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        self.assertIn('id="admin-section"', html)
        self.assertIn('id="viewer-help-section"', html)

    def test_operator_telemetry_panels_removed_from_viewer(self):
        """System Status and Ops Timeline are operator telemetry and live on the admin page."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        for removed in (
            "debug-section",
            "timeline-section",
            "timeline-list",
            "debug-pressure",
            "compact-panel-layout-btn",
            "reset-panel-layout-btn",
            "panel-layout-status",
        ):
            self.assertNotIn(f'id="{removed}"', html, f"{removed} should not be on the viewer")

    def test_system_status_lives_on_admin_page(self):
        """The admin page carries the System Status view and the viewer help says so."""
        admin = self.client.get("/admin.html")
        self.assertEqual(admin.status_code, 200)
        for present in ("system-status-section", "sysstatus-refresh-btn", "sysstatus-updated", "sysstatus-error"):
            self.assertIn(f'id="{present}"', admin.text)
        help_html = self.client.get("/viewer-help.html").text
        self.assertIn("Admin page", help_html)
        self.assertNotIn("Shift+C", help_html)

    def test_toggle_buttons_have_aria(self):
        """Verify toggle buttons have aria-expanded attribute."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        patterns = [
            r'id="toggle-admin-section"[^>]*aria-expanded="[^"]*"',
            r'id="toggle-viewer-help-section"[^>]*aria-expanded="[^"]*"',
        ]
        for pattern in patterns:
            match = re.search(pattern, html, re.IGNORECASE)
            self.assertIsNotNone(match, f"Button missing aria-expanded: {pattern}")

    def test_forecast_section_visible(self):
        """Verify 7-Day Forecast section exists."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn('id="forecast-section"', html)
        self.assertNotIn('id="toggle-forecast-section"', html)

    def test_first_run_overlay_includes_pws_fields(self):
        """Verify first-run setup exposes PWS configuration inputs."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn('id="fr-pws-enabled"', html)
        self.assertIn('id="fr-pws-key"', html)
        self.assertIn('id="fr-pws-provider"', html)
        self.assertIn('id="fr-pws-stations"', html)


if __name__ == '__main__':
    unittest.main()
