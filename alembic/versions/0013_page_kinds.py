"""Longer page kinds for added pages ("p:<name>") and the product and category layouts

Revision ID: 0013
Revises: 0012
"""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("kinyo_store_pages", "kind", type_=sa.String(48), existing_type=sa.String(20), existing_nullable=False)


def downgrade() -> None:
    op.execute("DELETE FROM kinyo_store_pages WHERE length(kind) > 20")
    op.alter_column("kinyo_store_pages", "kind", type_=sa.String(20), existing_type=sa.String(48), existing_nullable=False)
