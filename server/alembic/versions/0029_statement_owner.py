"""Preserve statement access independently of future promoter reassignment."""
import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("promoters", sa.Column("owner_since", sa.DateTime(timezone=True)))
    op.add_column("commission_bills", sa.Column("owner_user_id", sa.Integer, sa.ForeignKey("users.id")))
    op.create_index("ix_commission_bills_owner_user_id", "commission_bills", ["owner_user_id"])
    # Preserve existing visibility at cutover. Unassigned statements remain admin-only.
    op.execute("UPDATE commission_bills SET owner_user_id = "
               "(SELECT user_id FROM promoters WHERE promoters.id = commission_bills.promoter_id)")


def downgrade():
    op.drop_index("ix_commission_bills_owner_user_id", table_name="commission_bills")
    op.drop_column("commission_bills", "owner_user_id")
    op.drop_column("promoters", "owner_since")
