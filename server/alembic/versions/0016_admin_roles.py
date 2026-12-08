"""Preserve prior administrator access and record operational changes."""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("admin_accounts", sa.Column("role",sa.String(20),nullable=False,server_default="admin"))
    op.create_table("admin_audit",
        sa.Column("id",sa.Integer,primary_key=True),
        sa.Column("actor_id",sa.Integer,sa.ForeignKey("admin_accounts.id"),nullable=False),
        sa.Column("role",sa.String(20),nullable=False),
        sa.Column("method",sa.String(8),nullable=False),
        sa.Column("resource",sa.String(255),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False))

def downgrade():
    op.drop_table("admin_audit")
    op.drop_column("admin_accounts","role")
