"""plans: subscription plans with limits and premium features

Revision ID: 0009
Revises: 0008

Adds kinyo_plans (platform-wide, no RLS) and the store's plan fields. Seeds Free (default), Pro and
Business. Stores that already exist move to Business so nothing they use today gets locked.
"""
import json
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

ALL = {"analytics_full": True, "exports": True, "custom_design": True, "collections": True, "free_shipping": True}
PLANS = [
    ("free", "Free", "For trying Kinyo out.", 0, {"products": 20, "staff": 1}, {}, True, 0),
    ("pro", "Pro", "For growing shops.", 999, {"products": 200, "staff": 3},
     {k: True for k in ("analytics_full", "exports", "custom_design", "collections", "free_shipping")}, False, 1),
    ("business", "Business", "For established shops and teams.", 2499, {"products": None, "staff": 10}, ALL, False, 2),
]


def upgrade() -> None:
    op.create_table(
        'kinyo_plans',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('code', sa.String(40), nullable=False, unique=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('description', sa.String(300), nullable=False, server_default=''),
        sa.Column('price_monthly', sa.Numeric(12, 2), nullable=False, server_default='0'),
        sa.Column('limits', postgresql.JSONB(), nullable=False, server_default='{}'),
        sa.Column('features', postgresql.JSONB(), nullable=False, server_default='{}'),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    # at most one default plan
    op.create_index('uq_kinyo_plans_default', 'kinyo_plans', ['is_default'], unique=True, postgresql_where=sa.text('is_default'))
    op.add_column('kinyo_tenants', sa.Column('plan_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_plans.id', ondelete='SET NULL'), nullable=True))
    op.add_column('kinyo_tenants', sa.Column('plan_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('kinyo_tenants', sa.Column('feature_overrides', postgresql.JSONB(), nullable=False, server_default='{}'))

    conn = op.get_bind()
    ids = {}
    for code, name, desc, price, limits, features, default, sort in PLANS:
        ids[code] = uuid.uuid4()
        conn.execute(sa.text(
            "insert into kinyo_plans (id, code, name, description, price_monthly, limits, features, is_default, sort) "
            "values (:id, :code, :name, :desc, :price, cast(:limits as jsonb), cast(:features as jsonb), :d, :sort)"
        ), {"id": ids[code], "code": code, "name": name, "desc": desc, "price": price,
            "limits": json.dumps(limits), "features": json.dumps(features), "d": default, "sort": sort})
    conn.execute(sa.text("update kinyo_tenants set plan_id = :p"), {"p": ids["business"]})


def downgrade() -> None:
    op.drop_column('kinyo_tenants', 'feature_overrides')
    op.drop_column('kinyo_tenants', 'plan_expires_at')
    op.drop_column('kinyo_tenants', 'plan_id')
    op.drop_index('uq_kinyo_plans_default', table_name='kinyo_plans')
    op.drop_table('kinyo_plans')
