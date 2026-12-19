"""Cash checkout snapshots and monthly commission statements, no historical backfill."""
import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def ref(key, target, nullable=False, **kw):
    return sa.Column(key, sa.Integer, sa.ForeignKey(target + ".id"), nullable=nullable, **kw)


def upgrade():
    op.add_column("products", sa.Column("buyer_shipping_cents", sa.Integer, nullable=False, server_default="0"))
    op.create_table("order_finance",
        ref("order_id", "orders", primary_key=True),
        sa.Column("basis", sa.JSON, nullable=False),
        sa.Column("actual_shipping", sa.Integer),
        sa.Column("refunded", sa.Integer, nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True)),
        sa.Column("posted_period", sa.String(7)),
        sa.Column("dirty", sa.Boolean, nullable=False, index=True))
    op.create_table("finance_changes",
        sa.Column("id", sa.Integer, primary_key=True),
        ref("order_id", "orders", index=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("reference", sa.String(100), unique=True, nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        ref("actor", "admin_accounts", True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("commission_postings",
        ref("order_id", "orders", primary_key=True),
        sa.Column("period", sa.String(7), primary_key=True),
        ref("manager_id", "promoters", True, index=True),
        ref("channel_id", "promoters", True, index=True),
        sa.Column("figures", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("commission_bills",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("period", sa.String(7), index=True, nullable=False),
        ref("promoter_id", "promoters"),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(18, 0), nullable=False),
        sa.Column("carry", sa.Numeric(18, 0), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        ref("reviewed_by", "admin_accounts", True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        ref("paid_by", "admin_accounts", True),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("reference", sa.String(100), unique=True),
        sa.UniqueConstraint("promoter_id", "period"))


def downgrade():
    for table in ("commission_bills", "commission_postings", "finance_changes", "order_finance"):
        op.drop_table(table)
    op.drop_column("products", "buyer_shipping_cents")
