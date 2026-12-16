"""Aggregate dispatches by destination and Xray source."""
from alembic import op
import sqlalchemy as sa


revision = "042"
down_revision = "041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "destinationbucket",
        sa.Column("hour", sa.Integer(), nullable=False),
        sa.Column("host", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("route", sa.String(), nullable=False),
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
        sa.Column("last_seen", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("hour", "host", "scope", "route", "network", "port"),
    )
    op.create_index("ix_destinationbucket_last_seen", "destinationbucket", ["last_seen"])


def downgrade() -> None:
    op.drop_table("destinationbucket")
