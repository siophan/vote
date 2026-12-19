"""Commercial attribution pending first payment and versioned invitation policy."""
from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

NOTE = "V2 邀请首投通过奖励 10 朵，每日最多 3 次"


def _policy():
    return sa.table("flower_rule_versions", sa.column("id", sa.Integer),
                    sa.column("rules", sa.JSON), sa.column("note", sa.String),
                    sa.column("created_at", sa.DateTime(timezone=True)))


def upgrade():
    op.create_table("promotion_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("promoter_id", sa.Integer, sa.ForeignKey("promoters.id"), nullable=False),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("orders.id")))
    for field in ("user_id", "promoter_id"):
        op.create_index("ix_promotion_events_" + field, "promotion_events", [field])
    op.create_table("promotion_sources",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("promoter_id", sa.Integer, sa.ForeignKey("promoters.id"), nullable=False),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_promotion_sources_promoter_id", "promotion_sources", ["promoter_id"])
    op.add_column("user_attributions", sa.Column("source_origin", sa.String(12)))
    op.add_column("orders", sa.Column("source_captured_at", sa.DateTime(timezone=True)))
    op.add_column("orders", sa.Column("source_promoter_id", sa.Integer))
    with op.batch_alter_table("orders") as batch:
        batch.create_foreign_key("fk_orders_source_promoter", "promoters", ["source_promoter_id"], ["id"])
    op.create_index("ix_orders_source_promoter_id", "orders", ["source_promoter_id"])
    table = _policy()
    db = op.get_bind()
    rules = db.scalar(sa.select(table.c.rules).order_by(table.c.id.desc()).limit(1))
    if rules:
        rules["invite"] = dict(inviter=10, invitee_first=0, daily_limit=3)
        db.execute(table.insert().values(rules=rules, note=NOTE, created_at=sa.func.now()))


def downgrade():
    # Append the previous policy rather than deleting any ledger's version.
    table = _policy()
    db = op.get_bind()
    versions = db.execute(sa.select(table.c.rules, table.c.note).order_by(table.c.id.desc()).limit(2)).all()
    if len(versions) == 2 and versions[0].note == NOTE:
        db.execute(table.insert().values(rules=versions[1].rules, note="回退邀请策略", created_at=sa.func.now()))
    op.drop_index("ix_orders_source_promoter_id", table_name="orders")
    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("fk_orders_source_promoter", type_="foreignkey")
        batch.drop_column("source_promoter_id")
        batch.drop_column("source_captured_at")
    op.drop_column("user_attributions", "source_origin")
    op.drop_table("promotion_sources")
    op.drop_table("promotion_events")
