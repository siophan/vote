"""OPC intake and review history. Existing promoters keep their identities."""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "opc_applications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("real_name", sa.String(40), nullable=False),
        sa.Column("phone", sa.String(11), nullable=False),
        sa.Column("region", sa.JSON(), nullable=False),
        sa.Column("community", sa.String(100), nullable=False),
        sa.Column("direction", sa.String(20), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(300)),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("admin_accounts.id")),
        sa.Column("promoter_id", sa.Integer(), sa.ForeignKey("promoters.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("type IN ('OPC_MANAGER','CHANNEL_CENTER')", name="role"),
        sa.CheckConstraint("status IN ('pending','approved','rejected')", name="status"),
    )
    pending = sa.text("status = 'pending'")
    op.create_index("uq_opc_pending_user_role", "opc_applications", ["user_id", "type"],
                    unique=True, postgresql_where=pending, sqlite_where=pending)
    op.create_index("ix_opc_applicant_history", "opc_applications", ["user_id", "type", "id"])
    op.create_index("ix_opc_review_queue", "opc_applications", ["status", "id"])


def downgrade():
    op.drop_table("opc_applications")
