"""Record how long a request waited for the small model."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trace", sa.Column("judge_ms", sa.Float(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("trace", "judge_ms")
