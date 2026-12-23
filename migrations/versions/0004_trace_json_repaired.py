"""Record JSON repairs in traces."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trace", sa.Column("json_repaired", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("trace", "json_repaired")
