"""Storefront presentation flags. Keep existing catalogue visibility on upgrade."""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("display_tag", sa.String(16), nullable=False, server_default=""))
    op.add_column("products", sa.Column("is_new", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("products", sa.Column("direct_supply", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    for name in ("direct_supply", "is_new", "display_tag"):
        op.drop_column("products", name)
