"""Standing zones: keep the 大秧歌 zone (its ten events) outside the seasonal programme.

0018 retired event categories. The 大秧歌 events survive as plain events with no
season; this adds `zone_entries` and attaches them (matched by title), inserting
any that are missing. Plain SQL only, so later model changes cannot break it.
"""
from datetime import UTC, datetime

from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

EVENT_COLUMNS = ("title", "desc", "geo", "status_text", "emoji", "icon_key", "cover", "heat",
                 "participant_count", "like_count", "reward_text", "ai_allowed", "ai_label", "track",
                 "video_status", "featured", "sort_order", "created_at", "updated_at")


def upgrade():
    from app.zones import YANGGE, yangge_events

    zone_entries = op.create_table(
        "zone_entries",
        sa.Column("event_id", sa.Integer, sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone", sa.String(20), nullable=False),
    )
    events = sa.table("events", sa.column("id", sa.Integer), sa.column("season_id", sa.Integer),
                      *(sa.column(name) for name in EVENT_COLUMNS))
    season_entries = sa.table("season_entries", sa.column("event_id", sa.Integer))
    bind = op.get_bind()
    now = datetime.now(UTC)
    for row in yangge_events():
        event_id = bind.scalar(sa.select(events.c.id).where(events.c.title == row["title"], events.c.season_id.is_(None))
                               .order_by(events.c.id).limit(1))
        if event_id is None:
            values = {k: row[k] for k in EVENT_COLUMNS if k in row}
            event_id = bind.execute(sa.insert(events).values(**values, created_at=now, updated_at=now)
                                    .returning(events.c.id)).scalar_one()
        elif bind.scalar(sa.select(season_entries.c.event_id).where(season_entries.c.event_id == event_id)):
            continue
        bind.execute(sa.insert(zone_entries).values(event_id=event_id, zone=YANGGE))
    if bind.dialect.name == "postgresql":
        op.execute("SELECT setval(pg_get_serial_sequence('events','id'), greatest(coalesce(max(id), 1), "
                   "nextval(pg_get_serial_sequence('events','id'))), true) FROM events")


def downgrade():
    op.drop_table("zone_entries")
