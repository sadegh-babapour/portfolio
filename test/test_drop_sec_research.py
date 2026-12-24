"""The SEC research drop migration (20261223_11) and the deploy-time tz check (app/db_timezone.py)."""

import importlib.util
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import db_timezone

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def load(name):
    spec = importlib.util.spec_from_file_location(name[:11], VERSIONS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DropMigrationTest(unittest.TestCase):
    def setUp(self):
        self.drop = load("20261223_11_drop_sec_research.py")

    def test_follows_the_resume_migration(self):
        self.assertEqual(self.drop.down_revision, "20261023_10")
        heads = {load(p.name).down_revision for p in VERSIONS.glob("2*.py")}
        self.assertNotIn(self.drop.revision, heads, "nothing should come after it yet")

    def test_drops_exactly_what_the_four_migrations_created(self):
        created = []
        for name in reversed(self.drop.CREATING_MIGRATIONS):
            text = (VERSIONS / name).read_text()
            created += re.findall(r'drop_table\("(research_[a-z_]+)"', text)
        self.assertEqual(list(self.drop.RESEARCH_TABLES), created)
        self.assertEqual(len(created), 20)

    def test_only_research_tables_and_no_cascade(self):
        source = (VERSIONS / "20261223_11_drop_sec_research.py").read_text()
        self.assertNotIn("CASCADE", source.upper().replace("CASCADE_", ""))
        self.assertTrue(all(t.startswith("research_") for t in self.drop.RESEARCH_TABLES))


class TimezoneCheckTest(unittest.TestCase):
    at = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)

    def test_matching_clocks_pass(self):
        ok, line = db_timezone.describe(self.at, timedelta(hours=-6))
        self.assertTrue(ok)
        self.assertIn("Postgres UTC-06:00, Python UTC-06:00 -> OK", line)

    def test_an_old_postgres_zone_file_warns(self):
        ok, line = db_timezone.describe(self.at, timedelta(hours=-7))
        self.assertFalse(ok)
        self.assertIn("Postgres UTC-07:00", line)
        self.assertIn("WARNING", line)

    def test_the_query_only_reads(self):
        self.assertTrue(db_timezone.SQL.lower().startswith("select "))


if __name__ == "__main__":
    unittest.main()
