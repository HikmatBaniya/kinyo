"""Prevent concurrent open checkouts for the same tenant.

Revision ID: 0016
Revises: 0015
"""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_subscription_payments", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(sa.text("""
        UPDATE kinyo_subscription_payments
        SET expires_at = created_at + CASE WHEN provider = 'esewa' THEN interval '15 minutes' ELSE interval '30 minutes' END
        WHERE status = 'pending' AND expires_at IS NULL
    """))
    # Keep every ledger row. If an older app already created overlapping open attempts,
    # retain the newest one and quarantine earlier ones for payment reconciliation.
    op.execute(sa.text("""
        WITH ranked AS (
            SELECT id, row_number() OVER (PARTITION BY tenant_id ORDER BY created_at DESC, id DESC) AS n
            FROM kinyo_subscription_payments
            WHERE status IN ('pending', 'verification_error')
        )
        UPDATE kinyo_subscription_payments AS p
        SET status = 'cancelled',
            failure_reason = 'Superseded open checkout found during duplicate-payment protection; verify provider settlement manually.'
        FROM ranked AS r
        WHERE p.id = r.id AND r.n > 1
    """))
    op.create_index(
        "uq_kinyo_subscription_payments_open_tenant",
        "kinyo_subscription_payments",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'verification_error')"),
    )
    op.create_index(
        "uq_kinyo_subscription_payments_provider_txn",
        "kinyo_subscription_payments",
        ["provider", "provider_transaction_id"],
        unique=True,
        postgresql_where=sa.text("provider_transaction_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_kinyo_subscription_payments_provider_txn", table_name="kinyo_subscription_payments")
    op.drop_index("uq_kinyo_subscription_payments_open_tenant", table_name="kinyo_subscription_payments")
    op.drop_column("kinyo_subscription_payments", "expires_at")
