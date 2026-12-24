"""A read-only check that Postgres and Python agree on Calgary's clock.

Alberta moved to year-round UTC-6 in 2026, and each side carries its own copy of the time
zone database: Postgres for SQL such as `now() at time zone 'America/Edmonton'`
(app/admin/service.py), Python's zoneinfo for the dashboard and markets pages. If one copy
is older, the two disagree by an hour. Run by migrations/env.py on every
`alembic upgrade head`, which is Railway's pre-deploy step, so the result lands in the
deploy log. It only reads, and it never stops a deploy.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = "America/Edmonton"
EXPECTED = timedelta(hours=-6)
SQL = (
    "select now(), "
    f"(now() at time zone '{ZONE}') - (now() at time zone 'UTC')"
)


def _fmt(offset: timedelta) -> str:
    minutes = int(offset.total_seconds() // 60)
    sign = "-" if minutes < 0 else "+"
    hours, mins = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{mins:02d}"


def describe(at: datetime, postgres_offset: timedelta) -> tuple[bool, str]:
    """Compare the database's offset with Python's at the same instant."""
    python_offset = at.astimezone(ZoneInfo(ZONE)).utcoffset()
    ok = postgres_offset == python_offset == EXPECTED
    verdict = "OK" if ok else "WARNING: the clocks disagree or are not UTC-06:00"
    return ok, (
        f"tz check {ZONE}: Postgres {_fmt(postgres_offset)}, "
        f"Python {_fmt(python_offset)} -> {verdict}"
    )


def check(connection) -> str:
    """Run the check on a SQLAlchemy connection; returns the line to log."""
    from sqlalchemy import text

    at, offset = connection.execute(text(SQL)).one()
    return describe(at, offset)[1]
