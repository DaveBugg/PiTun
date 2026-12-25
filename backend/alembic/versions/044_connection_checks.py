"""Preserve existing switch history and add active check failures."""
from alembic import op
import sqlalchemy as sa


revision = "044"
down_revision = "043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("connectionswitch") as batch:
        batch.add_column(sa.Column("cause", sa.String(), nullable=True))
        batch.add_column(sa.Column("failed_checks", sa.Integer(), nullable=True))
    op.create_table(
        "connectioncheckfailure",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("node_id", sa.Integer(), nullable=False),
        sa.Column("cause", sa.String(), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
    )
    op.create_index("ix_connectioncheckfailure_ts", "connectioncheckfailure", ["ts"])


def downgrade() -> None:
    op.drop_table("connectioncheckfailure")
    with op.batch_alter_table("connectionswitch") as batch:
        batch.drop_column("failed_checks")
        batch.drop_column("cause")
