"""Bounded, anonymous diagnostics for the WeChat video player."""
import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "playback_errors",
        sa.Column("work_id", sa.Integer, sa.ForeignKey("submissions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("environment", sa.String(12), primary_key=True),
        sa.Column("platform", sa.String(12), primary_key=True),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("wechat_version", sa.String(24), nullable=False),
        sa.Column("app_version", sa.String(24), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("playback_errors")
