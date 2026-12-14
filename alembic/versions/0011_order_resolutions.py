"""Store cancellation and repayment requests separately from verified charges."""

import sqlalchemy as sa

from alembic import op

revision = "0011_order_resolutions"
down_revision = "0010_stage_amount_breakdown"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_stages", sa.Column("terms_version", sa.String(24), nullable=True))
    op.create_table(
        "order_resolutions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage_id", sa.String(36), sa.ForeignKey("payment_stages.id", ondelete="RESTRICT")),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(20)),
        sa.Column("review_note", sa.Text()),
        sa.Column("refund_toman", sa.BigInteger()),
        sa.Column("refund_reference", sa.String(80), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_order_resolutions_project_created", "order_resolutions", ["project_id", "created_at"])


def downgrade() -> None:
    op.drop_table("order_resolutions")
    op.drop_column("payment_stages", "terms_version")
