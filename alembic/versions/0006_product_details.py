"""product details: short description, brand, tags, featured; variant sale/cost price and order

Revision ID: 0006
Revises: 0005

Additive only: new nullable or defaulted columns, existing rows keep their data.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('kinyo_products', sa.Column('short_description', sa.String(length=300), server_default='', nullable=False))
    op.add_column('kinyo_products', sa.Column('brand', sa.String(length=120), server_default='', nullable=False))
    op.add_column('kinyo_products', sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False))
    op.add_column('kinyo_products', sa.Column('featured', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('kinyo_product_variants', sa.Column('compare_at_price', sa.Numeric(12, 2), nullable=True))
    op.add_column('kinyo_product_variants', sa.Column('cost_price', sa.Numeric(12, 2), nullable=True))
    op.add_column('kinyo_product_variants', sa.Column('position', sa.Integer(), server_default='0', nullable=False))
    op.create_index('ix_kinyo_products_tenant_created', 'kinyo_products', ['tenant_id', 'created_at'])


def downgrade() -> None:
    op.drop_index('ix_kinyo_products_tenant_created', table_name='kinyo_products')
    for c in ('position', 'cost_price', 'compare_at_price'):
        op.drop_column('kinyo_product_variants', c)
    for c in ('featured', 'tags', 'brand', 'short_description'):
        op.drop_column('kinyo_products', c)
