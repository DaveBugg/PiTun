"""Store extra endpoint observations separately from the main Xray tables."""
from alembic import op
import sqlalchemy as sa


revision = "041"
down_revision = "040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "endpointconnectionbucket",
        sa.Column("endpoint_id", sa.Integer(), nullable=False),
        sa.Column("endpoint_created_at", sa.DateTime(), nullable=False),
        sa.Column("resolution", sa.Integer(), nullable=False),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("node_id", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("endpoint_id", "endpoint_created_at", "resolution", "ts", "node_id"),
    )
    op.create_index("ix_endpointconnectionbucket_ts", "endpointconnectionbucket", ["ts"])


def downgrade() -> None:
    op.drop_table("endpointconnectionbucket")
