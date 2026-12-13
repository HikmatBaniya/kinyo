"""Track manual subscription payments and remove unused renewal preference.

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_subscription_payments", sa.Column("manual_note", sa.String(length=300), nullable=True))
    op.drop_column("kinyo_tenants", "autopay_enabled")


def downgrade() -> None:
    op.add_column("kinyo_tenants", sa.Column("autopay_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.drop_column("kinyo_subscription_payments", "manual_note")
