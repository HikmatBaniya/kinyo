"""coupons: discount codes, applied to carts and recorded on orders

Revision ID: 0026
Revises: 0025

Additive only: a new tenant-owned table (with row-level security), a nullable coupon code on carts,
and discount / coupon_code on orders (discount defaults to 0 so existing orders are unchanged).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

POLICY = ("CREATE POLICY tenant_isolation ON {t} "
          "USING (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
          "WITH CHECK (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)")


def upgrade() -> None:
    op.create_table(
        "kinyo_coupons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("value", sa.Numeric(12, 2), nullable=False),
        sa.Column("max_discount", sa.Numeric(12, 2)),
        sa.Column("min_subtotal", sa.Numeric(12, 2)),
        sa.Column("usage_limit", sa.Integer()),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_kinyo_coupons_tenant_id"),
        sa.CheckConstraint("value > 0", name="ck_kinyo_coupons_value_pos"),
        sa.CheckConstraint("kind in ('percent', 'fixed')", name="ck_kinyo_coupons_kind_ok"),
    )
    op.create_index("ix_kinyo_coupons_tenant_id", "kinyo_coupons", ["tenant_id"])
    op.execute("ALTER TABLE kinyo_coupons ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE kinyo_coupons FORCE ROW LEVEL SECURITY")
    op.execute(POLICY.format(t="kinyo_coupons"))
    op.add_column("kinyo_carts", sa.Column("coupon_code", sa.String(32)))
    op.add_column("kinyo_orders", sa.Column("discount", sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.add_column("kinyo_orders", sa.Column("coupon_code", sa.String(32)))


def downgrade() -> None:
    op.drop_column("kinyo_orders", "coupon_code")
    op.drop_column("kinyo_orders", "discount")
    op.drop_column("kinyo_carts", "coupon_code")
    op.drop_table("kinyo_coupons")
