"""Season calendar, reservations, attributed shares and entry groups."""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("seasons",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("title", sa.String(40), nullable=False),
        sa.Column("starts_on", sa.Date, nullable=False),
        sa.Column("ends_on", sa.Date, nullable=False))
    with op.batch_alter_table("events") as table:
        table.add_column(sa.Column("season_id", sa.Integer))
        table.create_foreign_key("fk_events_season_id_seasons", "seasons", ["season_id"], ["id"])
        table.create_index("ix_events_season_id", ["season_id"])
    op.add_column("submissions", sa.Column("entry_group", sa.String(40)))
    op.create_table("season_reservations",
        sa.Column("season_id", sa.Integer, sa.ForeignKey("seasons.id"), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True))
    op.create_table("work_referrals",
        sa.Column("work_id", sa.Integer, sa.ForeignKey("submissions.id"), primary_key=True),
        sa.Column("sender_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("viewer_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True))


def downgrade():
    op.drop_table("work_referrals")
    op.drop_table("season_reservations")
    op.drop_column("submissions", "entry_group")
    with op.batch_alter_table("events") as table:
        table.drop_index("ix_events_season_id")
        table.drop_constraint("fk_events_season_id_seasons", type_="foreignkey")
        table.drop_column("season_id")
    op.drop_table("seasons")
