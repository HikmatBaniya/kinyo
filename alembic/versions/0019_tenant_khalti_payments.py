"""Tenant Khalti credentials and order checkout references.

Revision ID: 0019
Revises: 0018
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kinyo_tenants", sa.Column("khalti_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("kinyo_tenants", sa.Column("khalti_public_key", sa.String(300), nullable=True))
    op.add_column("kinyo_tenants", sa.Column("khalti_secret_encrypted", sa.String(1000), nullable=True))
    op.add_column("kinyo_orders", sa.Column("payment_method", sa.String(20), nullable=False, server_default="cod"))
    op.add_column("kinyo_orders", sa.Column("payment_reference", sa.String(100), nullable=True))
    op.add_column("kinyo_orders", sa.Column("payment_checkout_url", sa.String(1000), nullable=True))
    op.create_unique_constraint("uq_kinyo_orders_payment_reference", "kinyo_orders", ["payment_reference"])


def downgrade() -> None:
    op.drop_constraint("uq_kinyo_orders_payment_reference", "kinyo_orders", type_="unique")
    op.drop_column("kinyo_orders", "payment_checkout_url")
    op.drop_column("kinyo_orders", "payment_reference")
    op.drop_column("kinyo_orders", "payment_method")
    op.drop_column("kinyo_tenants", "khalti_secret_encrypted")
    op.drop_column("kinyo_tenants", "khalti_public_key")
    op.drop_column("kinyo_tenants", "khalti_enabled")
