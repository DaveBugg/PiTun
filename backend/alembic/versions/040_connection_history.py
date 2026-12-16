"""Store per-node TCP counts and confirmed changes of the main route."""
from alembic import op
import sqlalchemy as sa


revision = "040"
down_revision = "039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connectionbucket",
        sa.Column("resolution", sa.Integer(), nullable=False),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("node_id", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("resolution", "ts", "node_id"),
    )
    op.create_table(
        "connectionswitch",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("previous_id", sa.Integer(), nullable=False),
        sa.Column("next_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
    )
    op.create_index("ix_connectionswitch_ts", "connectionswitch", ["ts"])


def downgrade() -> None:
    op.drop_table("connectionswitch")
    op.drop_table("connectionbucket")
