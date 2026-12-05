"""The redacting log filter must scrub secrets without breaking formatters.

uvicorn's AccessFormatter unpacks ``record.args`` as five values, so a filter
that flattens args to ``()`` makes every access-log line raise.
"""

import logging
import unittest

from uvicorn.logging import AccessFormatter

from app.redaction import SecretRedactingFilter


def _access_record(path: str) -> logging.LogRecord:
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:5000", "GET", path, "1.1", 200),
        exc_info=None,
    )


class SecretRedactingFilterTests(unittest.TestCase):
    def test_access_record_still_formats_with_uvicorn_formatter(self):
        record = _access_record("/api/bootstrap")
        self.assertTrue(SecretRedactingFilter().filter(record))
        self.assertEqual(len(record.args), 5)
        out = AccessFormatter("%(message)s", use_colors=False).format(record)
        self.assertEqual(out, '127.0.0.1:5000 - "GET /api/bootstrap HTTP/1.1" 200')

    def test_secret_in_arg_is_redacted_after_formatting(self):
        record = _access_record("/api/x?token=supersecretvalue")
        SecretRedactingFilter().filter(record)
        out = AccessFormatter("%(message)s", use_colors=False).format(record)
        self.assertNotIn("supersecretvalue", out)
        self.assertIn("[REDACTED]", out)
        self.assertEqual(record.args[4], 200)

    def test_secret_in_msg_and_plain_formatter(self):
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "password=hunter2 for %s", ("bob",), None)
        SecretRedactingFilter().filter(record)
        out = logging.Formatter("%(message)s").format(record)
        self.assertNotIn("hunter2", out)
        self.assertIn("bob", out)

    def test_secret_split_across_msg_and_arg_is_redacted(self):
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "token=%s", ("abc123xyz",), None)
        SecretRedactingFilter().filter(record)
        self.assertNotIn("abc123xyz", logging.Formatter("%(message)s").format(record))

    def test_dict_args_are_supported(self):
        record = logging.LogRecord(
            "t", logging.INFO, __file__, 1, "%(url)s %(n)d", ({"url": "/a?api_key=zzz999", "n": 3},), None
        )
        SecretRedactingFilter().filter(record)
        out = logging.Formatter("%(message)s").format(record)
        self.assertNotIn("zzz999", out)
        self.assertTrue(out.endswith(" 3"))


if __name__ == "__main__":
    unittest.main()
