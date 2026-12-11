"""team invitations: invite people by email, with or without a Kinyo account

Revision ID: 0008
Revises: 0007

Additive: a new tenant-owned table with the same row-level security as the others.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    status = postgresql.ENUM('pending', 'accepted', 'declined', 'revoked', name='kinyo_invite_status')
    status.create(op.get_bind())
    op.create_table(
        'kinyo_invitations',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('role', postgresql.ENUM(name='kinyo_role', create_type=False), nullable=False),
        sa.Column('status', postgresql.ENUM(name='kinyo_invite_status', create_type=False), server_default='pending', nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('invited_by', sa.UUID(), nullable=True),
        sa.Column('accepted_by', sa.UUID(), nullable=True),
        sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('send_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('email_error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['kinyo_tenants.id'], name='fk_kinyo_invitations_tenant_id_kinyo_tenants', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['invited_by'], ['kinyo_users.id'], name='fk_kinyo_invitations_invited_by_kinyo_users', ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['accepted_by'], ['kinyo_users.id'], name='fk_kinyo_invitations_accepted_by_kinyo_users', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name='pk_kinyo_invitations'),
        sa.UniqueConstraint('token_hash', name='uq_kinyo_invitations_token_hash'),
    )
    op.create_index('ix_kinyo_invitations_tenant_id', 'kinyo_invitations', ['tenant_id'])
    op.create_index('ix_kinyo_invitations_email', 'kinyo_invitations', ['email'])
    op.create_index('uq_kinyo_invitations_open', 'kinyo_invitations', ['tenant_id', 'email'], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))
    op.execute("ALTER TABLE kinyo_invitations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE kinyo_invitations FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON kinyo_invitations "
        "USING (current_setting('app.bypass_rls', true) = 'on' "
        "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (current_setting('app.bypass_rls', true) = 'on' "
        "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.drop_table('kinyo_invitations')
    op.execute("DROP TYPE kinyo_invite_status")
