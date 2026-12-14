"""Store hardware procurement and supporting file purposes."""

import sqlalchemy as sa

from alembic import op

revision = "0008_project_intake_details"
down_revision = "0007_website_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("parts_source", sa.String(16), nullable=True))
    op.add_column("attachments", sa.Column("purpose", sa.String(24), nullable=True))


def downgrade() -> None:
    op.drop_column("attachments", "purpose")
    op.drop_column("projects", "parts_source")
