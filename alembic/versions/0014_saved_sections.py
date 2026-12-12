"""saved sections: a seller's library of sections to reuse

Revision ID: 0014
Revises: 0013

kinyo_saved_sections is tenant-owned with row-level security, like the page tables.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

POLICY = ("CREATE POLICY tenant_isolation ON {t} "
          "USING (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
          "WITH CHECK (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)")


def upgrade() -> None:
    op.create_table(
        "kinyo_saved_sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("kinyo_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("type", sa.String(24), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_kinyo_saved_sections_tenant_id", "kinyo_saved_sections", ["tenant_id"])
    op.execute("ALTER TABLE kinyo_saved_sections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE kinyo_saved_sections FORCE ROW LEVEL SECURITY")
    op.execute(POLICY.format(t="kinyo_saved_sections"))


def downgrade() -> None:
    op.drop_table("kinyo_saved_sections")
