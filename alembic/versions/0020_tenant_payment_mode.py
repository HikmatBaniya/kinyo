"""Let each store choose which checkout methods to offer.

Revision ID: 0020
Revises: 0019
"""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_tenants", sa.Column("payment_mode", sa.String(20), nullable=False, server_default="cod"))
    # Preserve existing active Khalti setups as both methods; all other stores remain COD-only.
    op.execute("UPDATE kinyo_tenants SET payment_mode = 'both' WHERE khalti_enabled IS TRUE")


def downgrade() -> None:
    op.drop_column("kinyo_tenants", "payment_mode")
