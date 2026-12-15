"""Manage season publication, event registration, linked rewards and work covers."""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("seasons", sa.Column("publication", sa.String(16), nullable=False, server_default="published"))
    op.add_column("submissions", sa.Column("cover_url", sa.String(500)))
    with op.batch_alter_table("events") as b:
        b.add_column(sa.Column("entry_groups", sa.JSON))
        b.add_column(sa.Column("registration_ends_at", sa.DateTime(timezone=True)))
        b.add_column(sa.Column("reward_product_id", sa.Integer))
        b.create_foreign_key("fk_events_reward_product_id_products", "products", ["reward_product_id"], ["id"])
    # Seed scripts historically insert explicit IDs. Serial counters must advance before operator-created rows.
    if op.get_bind().dialect.name == "postgresql":
        for table in ("seasons", "events", "products", "categories"):
            op.execute(f"SELECT setval(pg_get_serial_sequence('{table}','id'), greatest(coalesce(max(id), 1), nextval(pg_get_serial_sequence('{table}','id'))), true) FROM {table}")

    from sqlalchemy.orm import Session
    from app.migration_compat import current_models
    from app.programme_rewards import link_initial_rewards
    with current_models(), Session(bind=op.get_bind()) as db:
        link_initial_rewards(db)
        db.commit()


def downgrade():
    with op.batch_alter_table("events") as b:
        b.drop_constraint("fk_events_reward_product_id_products", type_="foreignkey")
        for name in ("entry_groups", "registration_ends_at", "reward_product_id"):
            b.drop_column(name)
    op.drop_column("submissions", "cover_url")
    op.drop_column("seasons", "publication")
