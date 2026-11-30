"""Tests for the operator CLI (``subcent/cli.py``).

The CLI is the surface an operator uses during an incident, so these tests pin
the things that must not drift: argument validation exits with code 2, the audit
table renders every status, and a missing, empty or unreadable database is
reported instead of raising a traceback.
"""

from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

from subcent.cli import main

_SCHEMA = """
CREATE TABLE audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    amount REAL NOT NULL,
    recipient TEXT NOT NULL,
    rationale TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL
)
"""


def _run(*argv: str) -> tuple[int, str, str]:
    """Run ``main`` and return its exit code, stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "audit.db")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _write_rows(self, rows: list[tuple[str, float, str, str, str, str]]) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(_SCHEMA)
            conn.executemany(
                "INSERT INTO audit_logs (timestamp, amount, recipient, rationale, status, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )


class TestAuditOutput(CliTestCase):
    def test_every_status_is_rendered(self) -> None:
        self._write_rows(
            [
                ("2026-11-30T10:00:00Z", 12.5, "vendor-a", "monthly invoice", "APPROVED", ""),
                ("2026-11-30T10:01:00Z", 900.0, "vendor-b", "unlisted", "BLOCKED", "over limit"),
                ("2026-11-30T10:02:00Z", 40.0, "vendor-c", "", "PENDING", "awaiting approval"),
                ("2026-11-30T10:03:00Z", 3.0, "vendor-d", "", "FAILED", "card declined"),
            ]
        )

        code, out, err = _run("audit", "--db", self.db_path)

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("TIMESTAMP", out)
        self.assertIn("STATUS", out)
        self.assertIn("RECIPIENT", out)
        self.assertIn("APPROVED", out)
        self.assertIn("$12.50", out)
        self.assertIn("monthly invoice", out)
        self.assertIn("BLOCKED", out)
        # A blocked row leads with its reason; the rationale follows when there is one.
        self.assertIn("over limit (rationale: unlisted)", out)
        self.assertIn("PENDING", out)
        self.assertIn("awaiting approval", out)
        self.assertIn("FAILED", out)
        self.assertIn("card declined", out)

    def test_limit_keeps_the_most_recent_rows(self) -> None:
        self._write_rows(
            [
                ("2026-11-30T10:00:00Z", 1.0, "first", "", "APPROVED", ""),
                ("2026-11-30T10:01:00Z", 2.0, "second", "", "APPROVED", ""),
                ("2026-11-30T10:02:00Z", 3.0, "third", "", "APPROVED", ""),
            ]
        )

        code, out, _ = _run("audit", "--db", self.db_path, "--limit", "1")

        self.assertEqual(code, 0)
        self.assertIn("third", out)
        self.assertNotIn("first", out)
        self.assertNotIn("second", out)

    def test_long_values_are_truncated_inside_the_columns(self) -> None:
        self._write_rows(
            [
                (
                    "2026-11-30T10:00:00Z",
                    1.0,
                    "vendor-with-a-very-long-name-indeed",
                    "",
                    "APPROVED",
                    "",
                )
            ]
        )

        _, out, _ = _run("audit", "--db", self.db_path)

        self.assertIn("...", out)
        self.assertNotIn("vendor-with-a-very-long-name-indeed", out)


class TestMissingAndBrokenDatabases(CliTestCase):
    def test_missing_database_is_reported_and_not_created(self) -> None:
        missing = os.path.join(self.temp_dir.name, "absent.db")

        code, out, err = _run("audit", "--db", missing)

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("No audit database found", out)
        self.assertFalse(os.path.exists(missing))

    def test_empty_database_reports_no_transactions(self) -> None:
        self._write_rows([])

        code, out, _ = _run("audit", "--db", self.db_path)

        self.assertEqual(code, 0)
        self.assertIn("contains no recorded transactions", out)

    def test_corrupt_database_reports_an_error_not_a_traceback(self) -> None:
        with open(self.db_path, "wb") as stream:
            stream.write(b"this is not a sqlite database")

        code, out, err = _run("audit", "--db", self.db_path)

        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error reading audit database", err)
        self.assertNotIn("Traceback", err)


class TestArgumentValidation(CliTestCase):
    def test_non_integer_limit_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            _run("audit", "--limit", "ten")
        self.assertEqual(raised.exception.code, 2)

    def test_unknown_argument_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            _run("audit", "--nope")
        self.assertEqual(raised.exception.code, 2)

    def test_unknown_command_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            _run("reconcile")
        self.assertEqual(raised.exception.code, 2)

    def test_no_command_prints_help_and_exits_zero(self) -> None:
        code, out, err = _run()

        self.assertEqual(code, 0)
        self.assertIn("usage: subcent", out)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
