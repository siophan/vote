"""Per-member accessibility preferences."""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("accessibility", sa.JSON, nullable=True))


def downgrade():
    op.drop_column("users", "accessibility")
