"""Separate the components of a staged payment."""

import sqlalchemy as sa

from alembic import op

revision = "0010_stage_amount_breakdown"
down_revision = "0009_customer_web_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_stages", sa.Column("amount_breakdown", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("payment_stages", "amount_breakdown")
