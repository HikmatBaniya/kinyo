"""profile: photo, and signing out old sessions on password change

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('kinyo_users', sa.Column('avatar_url', sa.String(600), nullable=True))
    op.add_column('kinyo_users', sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('kinyo_users', sa.Column('password_changed_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('kinyo_users', 'password_changed_at')
    op.drop_column('kinyo_users', 'token_version')
    op.drop_column('kinyo_users', 'avatar_url')
