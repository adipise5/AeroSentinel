"""Create the job queue and attributed forecasts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_operations"
down_revision = None
SCHEMA = "aerosentinel_ops"


def upgrade():
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        *(
            sa.Column(name, sa.Text(), nullable=False)
            for name in ("model", "submitted_by", "key", "fingerprint", "kind", "incident", "state")
        ),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("approved_by", sa.Text()),
        sa.Column("recovery_id", sa.Uuid()),
        sa.Column("result", JSONB),
        sa.Column("error_code", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("model", "submitted_by", "key", name="uq_jobs_key"),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'awaiting_approval', 'succeeded', 'failed')",
            name="valid_job_state",
        ),
        schema=SCHEMA,
    )
    op.create_index("ix_jobs_queue", "jobs", ["model", "state", "created_at"], schema=SCHEMA)
    op.create_index(
        "ix_jobs_history", "jobs", ["model", "kind", "incident", "created_at"], schema=SCHEMA
    )
    op.create_table(
        "predictions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("station", sa.Text(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("record", JSONB, nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_predictions_history", "predictions", ["model", "station", "generated_at"], schema=SCHEMA
    )


def downgrade():
    op.drop_table("predictions", schema=SCHEMA)
    op.drop_table("jobs", schema=SCHEMA)
