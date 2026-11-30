"""
Idempotent Demo Action Proposal Seeder (Day 10).

Seeds 5 realistic proposals for the DEMO business ('DEMO - Sample Traders')
THROUGH proposal_intake_service.persist_drafts so all validation & SHA-256
hashing rules apply. Covers pending, approved, rejected, and dry-run executed states.
"""

import argparse
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import sys
from typing import Optional
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select

from backend.database.session import SessionLocal
from backend.models import Business, Customer, Expense, Invoice, User
from backend.models.constants import (
    INVOICE_STATUS_PAID,
    INVOICE_STATUS_VOID,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_REJECTED,
    USER_ROLE_OWNER,
)
from backend.scripts.seed_demo import DEMO_BIZ_NAME, DEMO_OWNER_EMAIL, seed_demo_data
from backend.services.proposal_intake_service import persist_drafts
from backend.services.proposal_service import decide_proposal, execute_proposal
from backend.services.query_filters import scoped


def seed_demo_proposals(business_id: Optional[uuid.UUID] = None) -> None:
    db = SessionLocal()
    try:
        if business_id is not None:
            biz = db.get(Business, business_id)
            if not biz:
                raise SystemExit(f"Business {business_id} not found.")
        else:
            biz = db.query(Business).filter(Business.name == DEMO_BIZ_NAME).first()
            if not biz:
                seed_demo_data(db)
                biz = db.query(Business).filter(Business.name == DEMO_BIZ_NAME).first()

        assert biz is not None
        owner = db.scalars(
            scoped(User, biz.id).where(User.email == DEMO_OWNER_EMAIL)
        ).first() or db.scalars(scoped(User, biz.id)).first()
        if not owner:
            raise SystemExit(f"No user found for business {biz.id}.")

        # Find actionable invoices with customer emails + an expense
        inv_rows = list(
            db.scalars(
                scoped(Invoice, biz.id).where(Invoice.status.notin_([INVOICE_STATUS_PAID, INVOICE_STATUS_VOID]))
            ).all()
        )
        cust_map = {c.id: c for c in db.scalars(scoped(Customer, biz.id)).all()}
        actionable_invs = [
            (inv, cust_map[inv.customer_id])
            for inv in inv_rows
            if inv.customer_id in cust_map
            and cust_map[inv.customer_id].email
            and (Decimal(inv.amount_total) - Decimal(inv.amount_paid)) > Decimal("0")
        ]
        exp_row = db.scalars(scoped(Expense, biz.id)).first()

        today_str = date.today().isoformat()
        drafts = []

        if actionable_invs:
            inv1, c1 = actionable_invs[0]
            out1 = Decimal(inv1.amount_total) - Decimal(inv1.amount_paid)
            drafts.append({
                "action_type": "invoice_reminder_email",
                "title": f"Send payment reminder for {inv1.invoice_number}",
                "rationale": f"Invoice {inv1.invoice_number} has {biz.currency} {out1} outstanding.",
                "risk_level": "medium",
                "idempotency_key": f"demo_seed:inv1:{inv1.id}",
                "payload": {
                    "invoice_id": str(inv1.id),
                    "to_email": c1.email,
                    "subject": f"Payment Reminder: Invoice {inv1.invoice_number}",
                    "body": f"Hello {c1.name}, please remit {biz.currency} {out1} for invoice {inv1.invoice_number}.",
                },
                "evidence": [
                    {"tool": "read_api", "metric": "invoice_outstanding", "value": str(out1), "as_of": today_str}
                ],
            })

        if len(actionable_invs) >= 2:
            inv2, c2 = actionable_invs[1]
            out2 = Decimal(inv2.amount_total) - Decimal(inv2.amount_paid)
            drafts.append({
                "action_type": "invoice_reminder_email",
                "title": f"Follow-up reminder for {inv2.invoice_number}",
                "rationale": f"High-priority overdue balance {biz.currency} {out2}.",
                "risk_level": "high",
                "idempotency_key": f"demo_seed:inv2:{inv2.id}",
                "payload": {
                    "invoice_id": str(inv2.id),
                    "to_email": c2.email,
                    "subject": f"Overdue Notice: Invoice {inv2.invoice_number}",
                    "body": f"Hello {c2.name}, invoice {inv2.invoice_number} ({biz.currency} {out2}) is overdue.",
                },
                "evidence": [
                    {"tool": "read_api", "metric": "invoice_outstanding", "value": str(out2), "as_of": today_str}
                ],
            })

        if exp_row is not None:
            drafts.append({
                "action_type": "expense_review",
                "title": f"Review {exp_row.category} expense ({biz.currency} {exp_row.amount})",
                "rationale": "Flagged for human verification of supporting receipt.",
                "risk_level": "low",
                "idempotency_key": f"demo_seed:exp:{exp_row.id}",
                "payload": {
                    "expense_id": str(exp_row.id),
                    "note": "Verify vendor invoice matches ledger entry.",
                },
                "evidence": [
                    {"tool": "read_api", "metric": "expense_amount", "value": str(exp_row.amount), "as_of": today_str}
                ],
            })

        drafts.append({
            "action_type": "cash_flow_alert",
            "title": "Low cash buffer threshold alert",
            "rationale": "Projected cash balance approaches safety buffer next week.",
            "risk_level": "high",
            "idempotency_key": f"demo_seed:cf_alert:{biz.id}",
            "payload": {
                "alert_type": "low_balance_buffer",
                "threshold": "50000.00",
                "projected_date": (date.today() + timedelta(days=7)).isoformat(),
                "message": "Review upcoming payables and accelerate receivables collection.",
            },
            "evidence": [],
        })

        drafts.append({
            "action_type": "other",
            "title": "Quarterly vendor terms audit",
            "rationale": "Periodic review of top vendor payment terms.",
            "risk_level": "medium",
            "idempotency_key": f"demo_seed:other:{biz.id}",
            "payload": {"scope": "top_5_vendors", "quarter": "Q3"},
            "evidence": [],
        })

        res = persist_drafts(
            db,
            business_id=biz.id,
            user_id=owner.id,
            drafts=drafts,
            agent_name="demo_seed",
        )
        created_ids = res["created"]

        # Transition a few newly created proposals to demonstrate mixed queue statuses
        if len(created_ids) >= 2:
            decide_proposal(
                db,
                business_id=biz.id,
                user_id=owner.id,
                role=USER_ROLE_OWNER,
                proposal_id=uuid.UUID(created_ids[1]),
                target_status=PROPOSAL_STATUS_APPROVED,
                note="Approved for dry-run execution demo",
            )
            execute_proposal(
                db,
                business_id=biz.id,
                user_id=owner.id,
                role=USER_ROLE_OWNER,
                proposal_id=uuid.UUID(created_ids[1]),
            )
        if len(created_ids) >= 3:
            decide_proposal(
                db,
                business_id=biz.id,
                user_id=owner.id,
                role=USER_ROLE_OWNER,
                proposal_id=uuid.UUID(created_ids[2]),
                target_status=PROPOSAL_STATUS_REJECTED,
                note="Receipt already verified offline",
            )
        if len(created_ids) >= 4:
            decide_proposal(
                db,
                business_id=biz.id,
                user_id=owner.id,
                role=USER_ROLE_OWNER,
                proposal_id=uuid.UUID(created_ids[3]),
                target_status=PROPOSAL_STATUS_APPROVED,
                note="Approved and awaiting execution",
            )

        print(
            f"seed_demo_proposals complete for business={biz.id}: "
            f"created={len(created_ids)}, duplicates={len(res['duplicates'])}, rejected={len(res['rejected'])}"
        )
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed demo action proposals idempotently")
    parser.add_argument("--business-id", type=str, default=None, help="Optional explicit business UUID")
    args = parser.parse_args()
    biz_uuid = uuid.UUID(args.business_id) if args.business_id else None
    seed_demo_proposals(business_id=biz_uuid)


if __name__ == "__main__":
    main()
