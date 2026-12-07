"""
Day 13 (M3): verify the cloud database and deployed API after deployment.

Read-only against the database (every query runs in a READ ONLY transaction). Checks:
  1. Connection string: connects, reports server version and whether SSL is in use.
  2. Migrations: alembic_version equals the repository head; every model table exists;
     no schema drift between the models and the live database.
  3. Demo data: the "DEMO - Sample Traders" business from backend/scripts/seed_demo.py exists
     with its owner user and at least the seeded row counts.
  4. API (optional, --api-url): /api/health, /api/health/db and the demo owner login.

Usage:
    python -m scripts.verify_cloud_db --database-url "postgresql+psycopg://..." --api-url https://<backend-host>
    # or set AGENTFI_VERIFY_DATABASE_URL / AGENTFI_VERIFY_API_URL instead of the flags

The URL is taken from the flag or AGENTFI_VERIFY_DATABASE_URL only, never from .env, so a local
.env can't be checked by mistake. The password is never printed.

Exit codes: 0 = every check passed, 1 = at least one check failed.
"""

import argparse
import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

DEMO_BIZ_NAME = "DEMO - Sample Traders"
DEMO_OWNER_EMAIL = "demo.owner@sampletraders.com"
# Minimum rows seed_demo.py creates for the demo business.
DEMO_MIN_ROWS = {"accounts": 2, "customers": 3, "vendors": 3, "transactions": 10, "invoices": 5, "expenses": 8}


class Report:
    def __init__(self):
        self.failed = 0

    def ok(self, msg):
        print(f"  PASS  {msg}")

    def fail(self, msg):
        self.failed += 1
        print(f"  FAIL  {msg}")

    def warn(self, msg):
        print(f"  WARN  {msg}")

    def section(self, title):
        print(f"\n{title}")


def repo_migration_heads():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    return set(ScriptDirectory.from_config(cfg).get_heads())


def model_metadata():
    from backend.database.session import Base
    import backend.models  # noqa: F401  registers every table on Base.metadata

    return Base.metadata


def check_database(url: str, r: Report) -> None:
    parsed = make_url(url)
    connect_args = {"connect_timeout": 10}
    if "sslmode" not in parsed.query:
        connect_args["sslmode"] = "require"  # same rule as backend/database/session.py

    r.section(f"1. Connection string  ({parsed.render_as_string(hide_password=True)})")
    if parsed.drivername != "postgresql+psycopg":
        r.fail(f"driver is '{parsed.drivername}', the backend expects 'postgresql+psycopg'")
    engine = create_engine(url, connect_args=connect_args)
    try:
        conn = engine.connect()
    except Exception as exc:
        r.fail(f"cannot connect: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return

    with conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        version = conn.execute(text("SHOW server_version")).scalar()
        r.ok(f"connected (PostgreSQL {version}, database '{conn.execute(text('SELECT current_database()')).scalar()}')")
        ssl = conn.execute(text("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")).scalar()
        if ssl:
            r.ok("connection uses SSL")
        elif parsed.host in ("localhost", "127.0.0.1"):
            r.warn("connection is not using SSL (acceptable for a local database only)")
        else:
            r.fail("connection is not using SSL")

        r.section("2. Migrations")
        heads = repo_migration_heads()
        tables = set(inspect(conn).get_table_names())
        if "alembic_version" not in tables:
            r.fail("alembic_version table missing: migrations were never applied")
        else:
            current = {row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))}
            if current == heads:
                r.ok(f"database is at the repository head ({', '.join(sorted(heads))})")
            else:
                r.fail(f"database revision {sorted(current)} != repository head {sorted(heads)}; "
                       "run: alembic -c backend/alembic.ini upgrade head")

        metadata = model_metadata()
        missing = sorted(set(metadata.tables) - tables)
        if missing:
            r.fail(f"missing tables: {', '.join(missing)}")
        else:
            r.ok(f"all {len(metadata.tables)} model tables exist")

        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext

        diffs = compare_metadata(MigrationContext.configure(conn), metadata)
        if diffs:
            kinds = {}
            for d in diffs:  # a diff is a tuple ('add_table', ...) or a list of ('modify_*', ...) tuples
                kind = (d[0] if isinstance(d, list) else d)[0]
                kinds[kind] = kinds.get(kind, 0) + 1
            summary = ", ".join(f"{k} x{n}" for k, n in sorted(kinds.items()))
            r.warn(f"{len(diffs)} difference(s) between models and database schema ({summary})")
        else:
            r.ok("no schema drift between models and database")

        r.section("3. Demo data")
        if missing:
            r.fail("skipped: tables are missing")
            return
        biz_rows = conn.execute(text("SELECT id FROM businesses WHERE name = :n"), {"n": DEMO_BIZ_NAME}).all()
        if not biz_rows:
            r.fail(f"demo business '{DEMO_BIZ_NAME}' not found; run: python backend/scripts/seed_demo.py")
            return
        if len(biz_rows) > 1:
            r.warn(f"{len(biz_rows)} businesses are named '{DEMO_BIZ_NAME}'; checking the first")
        biz_id = biz_rows[0][0]
        r.ok(f"demo business found (id {biz_id})")

        owner = conn.execute(
            text("SELECT role, is_active FROM users WHERE email = :e AND business_id = :b"),
            {"e": DEMO_OWNER_EMAIL, "b": biz_id},
        ).first()
        if owner and owner.role == "owner" and owner.is_active:
            r.ok(f"demo owner {DEMO_OWNER_EMAIL} exists and is active")
        else:
            r.fail(f"demo owner {DEMO_OWNER_EMAIL} missing, inactive or not an owner")

        for table, minimum in DEMO_MIN_ROWS.items():
            n = conn.execute(text(f"SELECT count(*) FROM {table} WHERE business_id = :b"), {"b": biz_id}).scalar()
            (r.ok if n >= minimum else r.fail)(f"{table}: {n} row(s) (seed creates {minimum})")

        latest = conn.execute(
            text("SELECT min(transaction_date), max(transaction_date) FROM transactions WHERE business_id = :b"),
            {"b": biz_id},
        ).first()
        if latest and latest[0]:
            print(f"  INFO  demo transactions span {latest[0]} to {latest[1]}")


def check_api(api_url: str, r: Report) -> None:
    import httpx

    base = api_url.rstrip("/")
    r.section(f"4. Deployed API  ({base})")
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for path, expect in (("/api/health", None), ("/api/health/db", {"database": "connected"})):
            try:
                res = client.get(base + path)
            except httpx.HTTPError as exc:
                r.fail(f"GET {path}: {type(exc).__name__}: {exc}")
                continue
            body = res.json() if "json" in res.headers.get("content-type", "") else res.text[:200]
            if res.status_code == 200 and (expect is None or all(body.get(k) == v for k, v in expect.items())):
                r.ok(f"GET {path} -> 200 {body}")
            else:
                r.fail(f"GET {path} -> {res.status_code} {body}")

        password = os.getenv("DEMO_USER_PASSWORD", "DemoSecurePassword123!")
        try:
            res = client.post(base + "/api/auth/login", json={"email": DEMO_OWNER_EMAIL, "password": password})
        except httpx.HTTPError as exc:
            r.fail(f"demo login: {type(exc).__name__}: {exc}")
            return
        if res.status_code == 200 and res.json().get("access_token"):
            r.ok("demo owner can log in through the deployed API")
        else:
            r.fail(f"demo login -> {res.status_code} {res.text[:200]}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", default=os.getenv("AGENTFI_VERIFY_DATABASE_URL"))
    parser.add_argument("--api-url", default=os.getenv("AGENTFI_VERIFY_API_URL"))
    args = parser.parse_args(argv)
    if not args.database_url and not args.api_url:
        parser.error("give --database-url and/or --api-url (or the AGENTFI_VERIFY_* environment variables)")

    r = Report()
    if args.database_url:
        check_database(args.database_url, r)
    if args.api_url:
        check_api(args.api_url, r)

    print(f"\n{'ALL CHECKS PASSED' if not r.failed else f'{r.failed} CHECK(S) FAILED'}")
    return 0 if not r.failed else 1


if __name__ == "__main__":
    sys.exit(main())
