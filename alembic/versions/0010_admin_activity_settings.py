"""admin activity log and platform settings

Revision ID: 0010
Revises: 0009

Two platform-wide tables (no RLS): kinyo_admin_actions, an append-only log of what platform admins
change, and kinyo_platform_settings, one row of switches. The settings row starts with
auto-approve copied from the server's current config so behaviour doesn't change on upgrade.
"""
import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'kinyo_admin_actions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('actor_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('kinyo_users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('actor_name', sa.String(120), nullable=False),
        sa.Column('action', sa.String(60), nullable=False),
        sa.Column('target_type', sa.String(20), nullable=False),
        sa.Column('target_id', sa.String(64), nullable=True),
        sa.Column('target_label', sa.String(200), nullable=False, server_default=''),
        sa.Column('details', postgresql.JSONB(), nullable=False, server_default='{}'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_kinyo_admin_actions_action', 'kinyo_admin_actions', ['action'])
    op.create_index('ix_kinyo_admin_actions_target_id', 'kinyo_admin_actions', ['target_id'])
    op.create_index('ix_kinyo_admin_actions_created_at', 'kinyo_admin_actions', ['created_at'])

    op.create_table(
        'kinyo_platform_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('signups_open', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('auto_approve_stores', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('reserved_slugs', postgresql.JSONB(), nullable=False, server_default='[]'),
        sa.Column('announcement', sa.String(300), nullable=False, server_default=''),
        sa.Column('announcement_tone', sa.String(10), nullable=False, server_default='info'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_kinyo_platform_settings_single_row'),
    )
    auto = os.environ.get("AUTO_APPROVE_STORES", "true").strip().lower() not in ("0", "false", "no", "off")
    op.execute(sa.text("insert into kinyo_platform_settings (id, auto_approve_stores) values (1, :a)").bindparams(a=auto))


def downgrade() -> None:
    op.drop_table('kinyo_platform_settings')
    op.drop_index('ix_kinyo_admin_actions_created_at', table_name='kinyo_admin_actions')
    op.drop_index('ix_kinyo_admin_actions_target_id', table_name='kinyo_admin_actions')
    op.drop_index('ix_kinyo_admin_actions_action', table_name='kinyo_admin_actions')
    op.drop_table('kinyo_admin_actions')
