"""audit_events table with composite daily-cap index, RLS, and append-only trigger

Revision ID: 0003_audit_events
Revises: 0002_import_batches
Create Date: 2026-11-28 20:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_audit_events"
down_revision: Union[str, None] = "0002_import_batches"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_type", sa.String(length=30), server_default="user", nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_audit_events_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )

    op.create_index("ix_audit_events_business_id", "audit_events", ["business_id"], unique=False)
    op.create_index(
        "ix_audit_events_biz_type_created",
        "audit_events",
        ["business_id", "event_type", "created_at"],
        unique=False,
    )

    # Enable Row-Level Security (RLS) on audit_events
    op.execute("ALTER TABLE public.audit_events ENABLE ROW LEVEL SECURITY;")

    # Append-only immutability trigger on audit_events (blocks UPDATE; allows ON DELETE CASCADE cleanup)
    op.execute("""
        CREATE OR REPLACE FUNCTION public.prevent_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only: % is not permitted', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE ON public.audit_events
        FOR EACH ROW EXECUTE FUNCTION public.prevent_audit_mutation();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_immutable ON public.audit_events;")
    op.execute("DROP FUNCTION IF EXISTS public.prevent_audit_mutation();")
    op.drop_index("ix_audit_events_biz_type_created", table_name="audit_events")
    op.drop_index("ix_audit_events_business_id", table_name="audit_events")
    op.drop_table("audit_events")
