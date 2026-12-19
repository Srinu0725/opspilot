"""Durable jobs and job transition audit.
Revision ID: f3b15f9af527
Revises: c8759a2101c2
"""
from alembic import op
import sqlalchemy as sa

revision = "f3b15f9af527"
down_revision = "c8759a2101c2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("investigation_jobs",
        sa.Column("incident_id",sa.String(36),sa.ForeignKey("incidents.incident_id",ondelete="CASCADE"),primary_key=True),
        sa.Column("state",sa.String(20),nullable=False),
        sa.Column("payload",sa.JSON(),nullable=False),
        sa.Column("attempt",sa.Integer(),nullable=False),
        sa.Column("available_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("lease_until",sa.DateTime(timezone=True)),
        sa.Column("lease_token",sa.String(36)),
        sa.Column("progress",sa.JSON()),
        sa.Column("actor",sa.String(64),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False))
    op.create_index("ix_investigation_jobs_claim","investigation_jobs",["state","available_at","lease_until"])
    op.create_table("investigation_job_audit",
        sa.Column("event_id",sa.String(36),primary_key=True),
        sa.Column("incident_id",sa.String(36),sa.ForeignKey("incidents.incident_id",ondelete="CASCADE"),nullable=False),
        sa.Column("actor",sa.String(64),nullable=False),
        sa.Column("event",sa.String(40),nullable=False),
        sa.Column("attempt",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False))
    op.create_index("ix_job_audit_incident","investigation_job_audit",["incident_id","created_at"])


def downgrade():
    op.drop_index("ix_job_audit_incident", table_name="investigation_job_audit")
    op.drop_table("investigation_job_audit")
    op.drop_index("ix_investigation_jobs_claim",table_name="investigation_jobs")
    op.drop_table("investigation_jobs")
