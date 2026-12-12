"""site editor foundations: store pages as section documents

Revision ID: 0012
Revises: 0011

kinyo_store_pages holds each store's page documents (draft and published) and kinyo_page_revisions a
copy of every published version. Both are tenant-owned with row-level security. No rows are created:
a store without a page row is drawn from its theme exactly as before. Business gets the new
site_editor feature; other plans can be given it from the admin Plans page.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None

POLICY = ("CREATE POLICY tenant_isolation ON {t} "
          "USING (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
          "WITH CHECK (current_setting('app.bypass_rls', true) = 'on' "
          "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)")


def upgrade() -> None:
    op.create_table(
        'kinyo_store_pages',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('draft', postgresql.JSONB(), nullable=False),
        sa.Column('published', postgresql.JSONB(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'kind', name='uq_kinyo_store_pages_tenant_id'),
    )
    op.create_index('ix_kinyo_store_pages_tenant_id', 'kinyo_store_pages', ['tenant_id'])
    op.create_table(
        'kinyo_page_revisions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('page_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_store_pages.id', ondelete='CASCADE'), nullable=False),
        sa.Column('doc', postgresql.JSONB(), nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_kinyo_page_revisions_tenant_id', 'kinyo_page_revisions', ['tenant_id'])
    op.create_index('ix_kinyo_page_revisions_page_id', 'kinyo_page_revisions', ['page_id'])
    for t in ('kinyo_store_pages', 'kinyo_page_revisions'):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(POLICY.format(t=t))
    op.execute("update kinyo_plans set features = features || '{\"site_editor\": true}'::jsonb where code = 'business'")


def downgrade() -> None:
    op.execute("update kinyo_plans set features = features - 'site_editor'")
    op.drop_table('kinyo_page_revisions')
    op.drop_table('kinyo_store_pages')
