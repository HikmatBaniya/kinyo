"""Store separate encrypted Discord webhooks for each notification category."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("kinyo_tenants", "discord_enabled")
    op.add_column(
        "kinyo_tenants",
        sa.Column("discord_channels", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("kinyo_tenants", "discord_channels")
    op.add_column("kinyo_tenants", sa.Column("discord_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
