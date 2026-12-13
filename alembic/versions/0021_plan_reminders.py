"""Track subscription reminder emails sent for each plan expiry."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "kinyo_tenants",
        sa.Column("plan_reminders_sent", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("kinyo_tenants", "plan_reminders_sent")
