"""Keep aggregate history when adding or dropping per-device counters."""
from alembic import op
import sqlalchemy as sa


revision = "043"
down_revision = "042"
branch_labels = None
depends_on = None

_TABLE = "destinationbucket"
_BASE = ("hour", "host", "scope", "route", "network", "port")


def _rebuild(devices: bool) -> None:
    fields = [sa.Column("client", sa.String(), nullable=False)] if devices else []
    keys = [*_BASE, "client"] if devices else list(_BASE)
    op.create_table(
        "destinationbucket_new",
        sa.Column("hour", sa.Integer(), nullable=False),
        sa.Column("host", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("route", sa.String(), nullable=False),
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        *fields,
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
        sa.Column("last_seen", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(*keys),
    )
    columns = ", ".join(_BASE)
    if devices:
        op.execute(f"INSERT INTO destinationbucket_new SELECT {columns}, 'off', attempts, errors, last_seen FROM {_TABLE}")
    else:
        op.execute(f"INSERT INTO destinationbucket_new SELECT {columns}, SUM(attempts), SUM(errors), MAX(last_seen) "
                   f"FROM {_TABLE} GROUP BY {columns}")
    op.drop_table(_TABLE)
    op.rename_table("destinationbucket_new", _TABLE)
    op.create_index("ix_destinationbucket_last_seen", _TABLE, ["last_seen"])


def upgrade() -> None:
    _rebuild(True)


def downgrade() -> None:
    _rebuild(False)
