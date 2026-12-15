from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

# The legacy V9 JPEGs include the full card caption and a badge.
COVERS = {
    "v9-event-joyful-baby.jpg": ("event-cover-97.webp", "fortune"),
    "v9-event-classic-song.jpg": ("event-cover-03.webp", "song"),
    "v9-event-talent-show.jpg": ("event-cover-01.webp", "talent"),
    "v9-event-newyear-craft.jpg": ("event-cover-13.webp", "craft"),
    "v9-event-winter-feast.jpg": ("event-cover-20.webp", "feast"),
    "v9-event-family-photo.jpg": ("event-cover-108.webp", "fortune"),
}


def upgrade():
    for name, size in (("subtitle", 100), ("category", 60), ("badge_image", 500)):
        op.add_column("events", sa.Column(name, sa.String(size), nullable=False, server_default=""))
    db = op.get_bind()
    rows = db.execute(sa.text("""
        SELECT e.id, e.season_id, e.title, e.track, e.cover FROM events e
        JOIN season_entries s ON s.event_id = e.id
        WHERE NOT e.is_regular ORDER BY e.sort_order, e.id
    """)).mappings().all()
    first = [r["cover"] for r in rows if r["season_id"] == 1]
    legacy_order = [list(COVERS)[i] for i in (5, 2, 1, 4, 3, 0)]
    events = sa.table("events", *(sa.column(k) for k in
                      ("id", "subtitle", "category", "title", "cover", "badge_image", "sort_order")))
    for row in rows:
        subtitle, _, category = row["track"].partition("·")
        subtitle = subtitle.strip()
        title = row["title"]
        head, sep, tail = title.partition("·")
        if sep and tail.strip() and head.strip() == subtitle:
            title = tail.strip()
        values = dict(subtitle=subtitle, category=category.strip(), title=title)
        if row["cover"] in COVERS:
            cover, badge = COVERS[row["cover"]]
            values.update(cover=cover, badge_image=f"theme-badge-{badge}.png")
            if row["season_id"] == 1 and first == legacy_order:
                values["sort_order"] = list(COVERS).index(row["cover"]) + 1
        db.execute(events.update().where(events.c.id == row["id"]).values(**values))


def downgrade():
    for name in ("badge_image", "category", "subtitle"):
        op.drop_column("events", name)
