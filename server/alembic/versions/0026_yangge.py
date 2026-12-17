"""Isolated 60-day campaign. Existing seasons, events and works are untouched."""
from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    def user(pk=False):
        return sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False, primary_key=pk)

    def work():
        return sa.Column("work_id", sa.Integer, sa.ForeignKey("yangge_works.id"), primary_key=True)

    def created():
        return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)

    op.create_table("yangge_works",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("period", sa.Integer, nullable=False),
        sa.Column("event_key", sa.String(40), nullable=False), user(),
        sa.Column("video_url", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("cover", sa.String(500), nullable=False),
        sa.Column("feed_token", sa.String(500)),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("reviewer_id", sa.Integer, sa.ForeignKey("admin_accounts.id")),
        created(), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("feed_token", name="uq_yangge_token"))
    op.create_index("ix_yangge_works_user_id", "yangge_works", ["user_id"])
    op.create_index("ix_yangge_list", "yangge_works", ["status", "period", "event_key"])
    live = sa.text("status <> 'rejected'")
    op.create_index("uq_yangge_video", "yangge_works", ["video_url"], unique=True,
                    postgresql_where=live, sqlite_where=live)
    op.create_table("yangge_votes", work(), user(True), created())
    op.create_table("yangge_reservations", sa.Column("period", sa.Integer, primary_key=True), user(True), created())
    op.create_table("yangge_awards", work(),
        sa.Column("kind", sa.String(12), primary_key=True),
        sa.Column("title", sa.String(60), nullable=False),
        sa.Column("flowers", sa.Integer, nullable=False),
        sa.Column("admin_id", sa.Integer, sa.ForeignKey("admin_accounts.id"), nullable=False), created())


def downgrade():
    for table in ("yangge_awards", "yangge_reservations", "yangge_votes", "yangge_works"):
        op.drop_table(table)
