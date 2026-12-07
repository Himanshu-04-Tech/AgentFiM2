"""
Live integration tests (Supabase PostgreSQL) for Day 12 agent data gaps:
* read_api.fetch_open_invoices / case-insensitive category filters / data coverage
* engine_data_bridge: agent finance tools answer for a real UUID tenant
* tenant isolation of the bridge
"""

from datetime import date
from decimal import Decimal
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.database.session import SessionLocal
from backend.main import app
from backend.services import read_api
from backend.services.engine_data_bridge import clear_cache, load_finance_data_from_db
from tests.test_backend_read_integration import _import_fixture, _register_and_login
from tests.db_guard import requires_database

pytestmark = [pytest.mark.integration, requires_database]


def _tenant_with_fixtures(client: TestClient):
    token, user = _register_and_login(client, "owner")
    _import_fixture(client, token, "transactions_ok.csv", "transactions")
    _import_fixture(client, token, "invoices_ok.csv", "invoices")
    _import_fixture(client, token, "expenses_ok.csv", "expenses")
    return uuid.UUID(user["business_id"])


def test_open_invoices_include_partially_paid_and_compute_outstanding():
    client = TestClient(app)
    biz = _tenant_with_fixtures(client)
    with SessionLocal() as db:
        open_invs = read_api.fetch_open_invoices(db, biz, as_of=date(2026, 11, 30))
        numbers = {i.invoice_number: i for i in open_invs}
        # paid INV-2026-002 excluded; partially paid INV-2026-001 included (status filter 'sent' missed it)
        assert set(numbers) == {"INV-2026-001", "INV-2026-003"}
        assert numbers["INV-2026-001"].outstanding_amount == Decimal("40000.00")
        assert numbers["INV-2026-001"].customer_name == "Alpha Retail"

        by_amount = read_api.fetch_open_invoices(db, biz, as_of=date(2026, 11, 30), sort_by="amount_due")
        assert [i.invoice_number for i in by_amount] == ["INV-2026-001", "INV-2026-003"]

        # due 2026-10-30: 1 day overdue on 10-31, not overdue on 10-30
        assert "INV-2026-003" not in {
            i.invoice_number for i in read_api.fetch_open_invoices(db, biz, as_of=date(2026, 10, 30), overdue_only=True)
        }
        assert "INV-2026-003" in {
            i.invoice_number for i in read_api.fetch_open_invoices(db, biz, as_of=date(2026, 10, 31), overdue_only=True)
        }


def test_category_filters_are_case_insensitive_and_coverage_reports_ranges():
    client = TestClient(app)
    biz = _tenant_with_fixtures(client)
    with SessionLocal() as db:
        exact = read_api.fetch_expenses(db, biz, category="Office Supplies")
        loose = read_api.fetch_expenses(db, biz, category="  office supplies ")
        assert exact and [e.id for e in exact] == [e.id for e in loose]

        coverage = read_api.fetch_data_coverage(db, biz)
        assert coverage.transactions.count > 0
        assert coverage.invoices.min_date == date(2026, 10, 1)


def test_agent_tools_answer_for_real_db_tenant():
    from agents.invoice.finance_tools import get_overdue_invoices
    from agents.cashflow.finance_tools import get_financial_summary

    client = TestClient(app)  # create_app() installs the DB bridge
    biz = _tenant_with_fixtures(client)
    clear_cache()

    overdue = get_overdue_invoices(str(biz), today=date(2026, 11, 30))
    assert overdue.count == 2
    assert Decimal(str(overdue.total_amount)) == Decimal("58000.00")

    summary = get_financial_summary(str(biz), period="last_month", today=date(2026, 11, 30))
    assert summary.inflows > 0


def test_bridge_is_tenant_isolated_and_unknown_tenant_is_none():
    client = TestClient(app)
    biz_a = _tenant_with_fixtures(client)
    _token_b, user_b = _register_and_login(client, "owner")
    biz_b = uuid.UUID(user_b["business_id"])
    clear_cache()

    data_b = load_finance_data_from_db(str(biz_b))
    assert data_b is not None
    assert data_b.transactions == () and data_b.invoices == () and data_b.expenses == ()

    data_a = load_finance_data_from_db(str(biz_a))
    assert all(t.business_id == str(biz_a) for t in data_a.transactions)

    assert load_finance_data_from_db(str(uuid.uuid4())) is None
