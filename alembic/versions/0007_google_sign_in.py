"""google sign-in: optional password, google subject id

Revision ID: 0007
Revises: 0006

Additive: existing users keep their password hash.
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('kinyo_users', 'password_hash', existing_type=sa.String(length=255), nullable=True)
    op.add_column('kinyo_users', sa.Column('google_sub', sa.String(length=255), nullable=True))
    op.create_unique_constraint('uq_kinyo_users_google_sub', 'kinyo_users', ['google_sub'])


def downgrade() -> None:
    op.drop_constraint('uq_kinyo_users_google_sub', 'kinyo_users', type_='unique')
    op.drop_column('kinyo_users', 'google_sub')
    op.execute("update kinyo_users set password_hash = '!' where password_hash is null")
    op.alter_column('kinyo_users', 'password_hash', existing_type=sa.String(length=255), nullable=False)
