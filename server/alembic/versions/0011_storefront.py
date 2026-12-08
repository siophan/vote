"""Merchandising fields for the 龄花优选 storefront."""
from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("storefront", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("products", sa.Column("list_price", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("products", "list_price")
    op.drop_column("products", "storefront")
