"""Subscription payment ledger and provider controls.

Revision ID: 0015
Revises: 0014
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_platform_settings", sa.Column("payments_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("kinyo_platform_settings", sa.Column("khalti_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("kinyo_platform_settings", sa.Column("esewa_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("kinyo_tenants", sa.Column("autopay_enabled", sa.Boolean(), nullable=False, server_default="false"))
    status = postgresql.ENUM("pending", "paid", "failed", "cancelled", "verification_error",
                             name="kinyo_subscription_payment_status", create_type=False)
    status.create(op.get_bind(), checkfirst=True)
    op.create_table(
        "kinyo_subscription_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_plans.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("plan_name", sa.String(80), nullable=False),
        sa.Column("plan_before_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan_expires_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NPR"),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("status", status, nullable=False, server_default="pending"),
        sa.Column("provider_ref", sa.String(160), nullable=True),
        sa.Column("transaction_uuid", sa.String(80), nullable=False, unique=True),
        sa.Column("provider_transaction_id", sa.String(160), nullable=True),
        sa.Column("checkout_url", sa.String(1000), nullable=True),
        sa.Column("subscription_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("subscription_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.String(300), nullable=True),
        sa.Column("provider_payload", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_kinyo_subscription_payments_tenant_id", "kinyo_subscription_payments", ["tenant_id"])
    op.create_index("ix_kinyo_subscription_payments_tenant_created", "kinyo_subscription_payments", ["tenant_id", "created_at"])
    op.create_index("uq_kinyo_subscription_payments_provider_ref", "kinyo_subscription_payments", ["provider", "provider_ref"], unique=True, postgresql_where=sa.text("provider_ref IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_kinyo_subscription_payments_provider_ref", table_name="kinyo_subscription_payments")
    op.drop_index("ix_kinyo_subscription_payments_tenant_created", table_name="kinyo_subscription_payments")
    op.drop_index("ix_kinyo_subscription_payments_tenant_id", table_name="kinyo_subscription_payments")
    op.drop_table("kinyo_subscription_payments")
    op.drop_column("kinyo_tenants", "autopay_enabled")
    op.drop_column("kinyo_platform_settings", "esewa_enabled")
    op.drop_column("kinyo_platform_settings", "khalti_enabled")
    op.drop_column("kinyo_platform_settings", "payments_enabled")
    postgresql.ENUM(name="kinyo_subscription_payment_status").drop(op.get_bind(), checkfirst=True)
