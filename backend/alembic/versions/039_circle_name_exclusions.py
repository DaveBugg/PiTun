"""Remember name fragments excluded from a subscription-linked circle."""
from alembic import op
import sqlalchemy as sa

revision = "039"
down_revision = "038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nodecircle", sa.Column("excluded_name_parts", sa.String(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("nodecircle") as batch:
        batch.drop_column("excluded_name_parts")
