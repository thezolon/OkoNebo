#!/usr/bin/env python3
"""Static checks that admin.js escapes server-supplied values before innerHTML."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ADMIN_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "admin.js"


class AdminEscapingTests(unittest.TestCase):
    """Guard the HTML-building paths in the admin page."""

    @classmethod
    def setUpClass(cls):
        cls.source = ADMIN_JS.read_text(encoding="utf-8")

    def test_escape_html_is_defined(self):
        self.assertRegex(self.source, r"function escapeHtml\(value\)")

    def test_token_list_does_not_interpolate_raw_values(self):
        match = re.search(r"const rows = items\b.*?host\.innerHTML = rows;", self.source, re.S)
        self.assertIsNotNone(match, "agent token rows block not found")
        block = match.group(0)
        self.assertNotIn("${item.name", block)
        self.assertNotIn('data-token-id="${item.id}"', block)
        self.assertIn("escapeHtml(item.name", block)
        self.assertIn('data-token-id="${escapeHtml(item.id)}"', block)

    def test_timezone_options_are_escaped(self):
        match = re.search(r"function populateTimezoneSelect\(.*?el\.value = ", self.source, re.S)
        self.assertIsNotNone(match, "populateTimezoneSelect not found")
        self.assertIn('<option value="${escapeHtml(zone)}">${escapeHtml(zone)}</option>', match.group(0))


if __name__ == "__main__":
    unittest.main()
