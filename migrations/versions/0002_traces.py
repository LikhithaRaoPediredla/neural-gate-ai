"""Request traces."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    def required(name: str, kind: sa.types.TypeEngine) -> sa.Column:
        return sa.Column(name, kind, nullable=False)

    op.create_table(
        "trace",
        sa.Column("request_id", sa.Text, primary_key=True),
        required("created_at", sa.DateTime(timezone=True)),
        required("team_id", sa.Integer()),
        required("team_name", sa.Text()),
        required("session_id", sa.Text()),
        required("requested_model", sa.Text()),
        required("stream", sa.Boolean()),
        required("strategy", sa.Text()),
        required("provider", sa.Text()),
        required("model", sa.Text()),
        required("status", sa.Text()),
        required("status_code", sa.Integer()),
        required("error", sa.Text()),
        required("prompt_tokens", sa.Integer()),
        required("completion_tokens", sa.Integer()),
        required("usage_estimated", sa.Boolean()),
        required("cost_micro_inr", sa.BigInteger()),
        required("latency_ms", sa.Float()),
        required("first_token_ms", sa.Float()),
        required("overhead_ms", sa.Float()),
        required("cache_hit", sa.Boolean()),
        required("fallback", sa.Boolean()),
        required("pii_redacted", sa.Integer()),
        required("attempts", postgresql.JSONB()),
    )
    op.create_index("ix_trace_created_at", "trace", ["created_at"])
    op.create_index("ix_trace_team_id_created_at", "trace", ["team_id", "created_at"])
    op.create_index("ix_trace_session_id", "trace", ["session_id"], postgresql_where="session_id <> ''")


def downgrade() -> None:
    op.drop_table("trace")
