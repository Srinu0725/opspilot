"""Add immutable local diagnostic review records.

Revision ID: c8759a2101c2
Revises: e145a2705cd3
"""
from alembic import op
import sqlalchemy as sa

revision="c8759a2101c2"
down_revision="e145a2705cd3"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table(
        "diagnostic_reviews",
        sa.Column("incident_id",sa.String(36),sa.ForeignKey("incidents.incident_id",ondelete="CASCADE"),primary_key=True),
        sa.Column("action_id",sa.String(64),primary_key=True),
        sa.Column("decision",sa.String(10),nullable=False),
        sa.Column("reason",sa.Text(),nullable=False),
        sa.Column("proposal",sa.Text(),nullable=False),
        sa.Column("reviewer",sa.String(64),nullable=False),
        sa.Column("reviewed_at",sa.DateTime(timezone=True),nullable=False),
    )


def downgrade():
    op.drop_table("diagnostic_reviews")
