"""Store one-time customer sign-in links and browser sessions."""

import sqlalchemy as sa

from alembic import op

revision = "0009_customer_web_sessions"
down_revision = "0008_project_intake_details"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customer_web_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("csrf_token", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_customer_web_sessions_customer_id", "customer_web_sessions", ["customer_id"])
    op.create_index("ix_customer_web_sessions_token_digest", "customer_web_sessions", ["token_digest"], unique=True)


def downgrade() -> None:
    op.drop_table("customer_web_sessions")
