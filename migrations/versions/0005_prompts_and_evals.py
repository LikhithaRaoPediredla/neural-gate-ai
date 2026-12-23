"""Prompt registry, datasets and evaluation runs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _required(name: str, kind: sa.types.TypeEngine, **options: object) -> sa.Column:
    return sa.Column(name, kind, nullable=False, **options)


def _parent(name: str, target: str) -> sa.Column:
    return sa.Column(name, sa.Integer, sa.ForeignKey(target, ondelete="CASCADE"), nullable=False)


def _id(kind: type = sa.Integer) -> sa.Column:
    return sa.Column("id", kind, primary_key=True, autoincrement=True)


def _created_at() -> sa.Column:
    return _required("created_at", sa.DateTime(timezone=True), server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "prompt",
        _id(),
        _parent("team_id", "team.id"),
        _required("name", sa.Text()),
        _required("live_version", sa.Integer()),
        sa.UniqueConstraint("team_id", "name", name="uq_prompt_team_name"),
    )
    op.create_table(
        "prompt_version",
        _id(),
        _parent("prompt_id", "prompt.id"),
        _required("version", sa.Integer()),
        _required("messages", JSONB()),
        _created_at(),
        sa.UniqueConstraint("prompt_id", "version", name="uq_prompt_version_number"),
    )
    op.create_table(
        "dataset",
        _id(),
        _parent("team_id", "team.id"),
        _required("name", sa.Text()),
        _required("cases", JSONB()),
        sa.UniqueConstraint("team_id", "name", name="uq_dataset_team_name"),
    )
    op.create_table(
        "eval_run",
        _id(),
        _parent("team_id", "team.id"),
        _required("prompt_name", sa.Text()),
        _required("dataset_name", sa.Text()),
        _required("versions", JSONB()),
        _required("models", JSONB()),
        _required("cases", JSONB()),
        _required("status", sa.Text()),
        _required("error", sa.Text()),
        _created_at(),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_eval_run_status", "eval_run", ["status"])
    op.create_table(
        "eval_result",
        _id(sa.BigInteger),
        _parent("run_id", "eval_run.id"),
        _required("version", sa.Integer()),
        _required("model", sa.Text()),
        _required("case_index", sa.Integer()),
        _required("passed", sa.Boolean()),
        _required("output", sa.Text()),
        _required("error", sa.Text()),
        _required("latency_ms", sa.Float()),
        _required("cost_micro_inr", sa.BigInteger()),
        sa.UniqueConstraint("run_id", "version", "model", "case_index", name="uq_eval_result_cell"),
    )
    op.add_column("trace", _required("prompt_name", sa.Text(), server_default=""))
    op.add_column("trace", _required("prompt_version", sa.Integer(), server_default="0"))


def downgrade() -> None:
    op.drop_column("trace", "prompt_version")
    op.drop_column("trace", "prompt_name")
    for table in ("eval_result", "eval_run", "dataset", "prompt_version", "prompt"):
        op.drop_table(table)
