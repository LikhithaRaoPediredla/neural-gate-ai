"""Teams, API keys and routing policies."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "team",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("name", sa.Text, nullable=False, unique=True),
        sa.Column("budget_micro_inr", sa.BigInteger),
        sa.Column("token_budget", sa.BigInteger),
        sa.Column("blocked_topics", postgresql.JSONB, nullable=False, server_default="[]"),
        _created_at(),
    )
    op.create_table(
        "api_key",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("team_id", sa.Integer, sa.ForeignKey("team.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key_hash", sa.Text, nullable=False, unique=True),
        sa.Column("key_prefix", sa.Text, nullable=False),
        sa.Column("rpm_limit", sa.Integer),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _created_at(),
    )
    op.create_index("ix_api_key_team_id", "api_key", ["team_id"])
    op.create_table(
        "routing_policy",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("team_id", sa.Integer, sa.ForeignKey("team.id", ondelete="CASCADE"), nullable=False),
        sa.Column("route", sa.Text, nullable=False),
        sa.Column("strategy", sa.Text, nullable=False),
        sa.UniqueConstraint("team_id", "route", name="uq_routing_policy_team_route"),
    )


def downgrade() -> None:
    op.drop_table("routing_policy")
    op.drop_table("api_key")
    op.drop_table("team")
