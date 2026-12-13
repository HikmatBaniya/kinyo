"""Store provider checkout errors separately from ledger status.

Revision ID: 0018
Revises: 0017
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_subscription_payments", sa.Column("checkout_error", sa.String(length=300), nullable=True))


def downgrade() -> None:
    op.drop_column("kinyo_subscription_payments", "checkout_error")
