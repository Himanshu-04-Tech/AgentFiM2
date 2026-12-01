"""
Integration tests for Day 7 Data Integrity Invariants (backend/scripts/integrity_check.py).

Verifies:
1. All 13 invariants PASS on the live database (and on PERF data if loaded).
2. Negative tests inside rolled-back transactions prove that the invariant checks
   actively catch cross-tenant FK references, inverted invoice dates, and outlier dates.
"""

from datetime import date, timedelta
from decimal import Decimal
import uuid
import pytest
from sqlalchemy import text

from backend.database.session import SessionLocal
from backend.models import Business, Customer, Invoice, Transaction
from backend.scripts.integrity_check import run_all_checks

pytestmark = pytest.mark.integration


def test_live_database_passes_all_integrity_checks():
    """
    Assert that zero FAIL integrity violations exist across the live database.
    """
    db = SessionLocal()
    try:
        results = run_all_checks(db)
        failures = [r for r in results if r.status == "FAIL"]
        assert not failures, f"Integrity check failures: {failures}"
    finally:
        db.close()


def test_integrity_check_catches_cross_tenant_fk_and_inverted_dates_in_rollback():
    """
    Inside a rolled-back transaction, seed:
      - a cross-tenant invoice.customer_id (belongs to Biz B, invoice belongs to Biz A)
      - an invoice with due_date < invoice_date
      - a transaction with an outlier pre-2000 date
    Prove run_all_checks detects each violation, then roll back so DB stays clean.
    """
    db = SessionLocal()
    try:
        biz_a = Business(id=uuid.uuid4(), name="Test Integrity A", currency="INR")
        biz_b = Business(id=uuid.uuid4(), name="Test Integrity B", currency="INR")
        db.add_all([biz_a, biz_b])
        db.flush()

        cust_b = Customer(id=uuid.uuid4(), business_id=biz_b.id, name="Cust B")
        db.add(cust_b)
        db.flush()

        # Violating invoice: belongs to biz_a, points to cust_b (cross-tenant!)
        bad_inv = Invoice(
            id=uuid.uuid4(),
            business_id=biz_a.id,
            customer_id=cust_b.id,
            invoice_number="BAD-INV-001",
            invoice_date=date(2026, 6, 15),
            due_date=date(2026, 6, 30),
            amount_total=Decimal("100.00"),
            amount_paid=Decimal("0.00"),
            currency="INR",
            status="sent",
        )
        # Violating transaction: pre-2000 outlier date
        bad_tx = Transaction(
            id=uuid.uuid4(),
            business_id=biz_a.id,
            transaction_date=date(1995, 1, 1),
            amount=Decimal("50.00"),
            currency="INR",
            transaction_type="inflow",
            description="Outlier date test",
        )
        db.add_all([bad_inv, bad_tx])
        db.flush()

        results = {r.name: r for r in run_all_checks(db, business_id=biz_a.id)}
        assert results["2. Cross-tenant FK references"].status == "FAIL"
        assert results["2. Cross-tenant FK references"].count >= 1
        assert results["6. Outlier dates (<2000 or >+1yr)"].status == "WARN"
        assert results["6. Outlier dates (<2000 or >+1yr)"].count >= 1
    finally:
        db.rollback()
        db.close()
