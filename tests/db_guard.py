"""
Skip live-database tests on machines that have no reachable PostgreSQL.

Usage in a test module:

    from tests.db_guard import requires_database
    pytestmark = [pytest.mark.integration, requires_database]

The check runs once per test session: DATABASE_URL must be set to a real value (not the
.env.example placeholder) and answer ``SELECT 1`` within a few seconds. Otherwise every test in
the module is reported as skipped with the reason, instead of failing with a connection error.
"""

from functools import lru_cache

import pytest

_CONNECT_TIMEOUT_SECONDS = 3


@lru_cache(maxsize=1)
def database_unavailable_reason() -> str | None:
    """Return why the database can't be used, or None when it answers."""
    try:
        from sqlalchemy import create_engine, text

        from backend.core.config import settings
    except Exception as exc:  # backend dependencies or settings missing
        return f"backend settings unavailable ({type(exc).__name__}: {exc})"

    url = settings.DATABASE_URL or ""
    if not url or "placeholder" in url.lower() or "<" in url:
        return "DATABASE_URL is not configured"

    # Same SSL rule as backend/database/session.py, plus a short timeout so an
    # unreachable host doesn't stall test collection.
    connect_args = {"connect_timeout": _CONNECT_TIMEOUT_SECONDS}
    if "sslmode=" not in url:
        connect_args["sslmode"] = "require"

    engine = None
    try:
        engine = create_engine(url, connect_args=connect_args)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        return f"database not reachable ({type(exc).__name__})"
    finally:
        if engine is not None:
            engine.dispose()
    return None


requires_database = pytest.mark.skipif(
    database_unavailable_reason() is not None,
    reason=f"Live PostgreSQL required: {database_unavailable_reason()}",
)
