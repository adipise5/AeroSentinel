"""Store trace propagation headers alongside durable jobs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_job_trace_context"
down_revision = "0001_operations"
SCHEMA = "aerosentinel_ops"


def upgrade():
    op.add_column(
        "jobs",
        sa.Column("trace_context", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        schema=SCHEMA,
    )


def downgrade():
    op.drop_column("jobs", "trace_context", schema=SCHEMA)
