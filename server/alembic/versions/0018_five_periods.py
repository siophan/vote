"""Retire event categories and create configurable entries within configurable seasons."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.orm import Session

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    fk = next(f for f in sa.inspect(bind).get_foreign_keys("events") if f["constrained_columns"] == ["category_id"])
    with op.batch_alter_table("events") as batch:
        batch.drop_constraint(fk["name"], type_="foreignkey")
        batch.drop_index("ix_events_category_id")
        batch.drop_column("category_id")
        title_unique = next(u for u in sa.inspect(bind).get_unique_constraints("events") if u["column_names"] == ["title"])
        batch.drop_constraint(title_unique["name"],type_="unique")
    op.drop_table("categories")
    op.add_column("seasons",sa.Column("sort_order",sa.Integer,nullable=False,server_default="0"))
    op.create_table("season_entries", sa.Column("event_id",sa.Integer,sa.ForeignKey("events.id",ondelete="CASCADE"),primary_key=True))
    from app.migration_compat import current_models
    from app.season_programme import seed_seasons
    with current_models(), Session(bind=bind) as db:
        seed_seasons(db,upgrading=True)
        db.commit()


def downgrade():
    raise RuntimeError("旧赛事分类数据已按要求删除，恢复分类需使用迁移前备份")
