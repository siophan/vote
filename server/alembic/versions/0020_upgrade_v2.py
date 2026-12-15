"""Upgrade v2: OPC commission model, regular events, platform-find submissions, invite codes, order profit & completion."""

from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    # 1. users.invite_code
    op.add_column("users", sa.Column("invite_code", sa.String(24), nullable=True))
    op.create_index("ix_users_invite_code", "users", ["invite_code"], unique=True)

    # 2. events: regular standing events & programme metadata
    op.add_column("events", sa.Column("is_regular", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("events", sa.Column("topic_tag", sa.String(80), nullable=False, server_default=""))
    op.add_column("events", sa.Column("interactive_tag", sa.String(80), nullable=False, server_default=""))
    op.add_column("events", sa.Column("share_template", sa.String(300), nullable=False, server_default=""))
    op.create_index("ix_events_is_regular", "events", ["is_regular"])

    # 3. submissions: platform_find mode + nullable video_url + updated partial unique index
    op.drop_index("uq_submissions_live_video", table_name="submissions")
    op.add_column("submissions", sa.Column("submit_mode", sa.String(20), nullable=False, server_default="link"))
    op.add_column("submissions", sa.Column("finder_nickname", sa.String(80), nullable=True))
    with op.batch_alter_table("submissions") as batch:
        batch.alter_column("video_url", existing_type=sa.String(1000), nullable=True)
    op.create_index(
        "uq_submissions_live_video",
        "submissions",
        ["video_url"],
        unique=True,
        postgresql_where=sa.text("status <> 'rejected' AND video_url IS NOT NULL"),
        sqlite_where=sa.text("status <> 'rejected' AND video_url IS NOT NULL"),
    )

    # 4. products & orders: cost / shipping cost / net_profit snapshot / completed_at
    op.add_column("products", sa.Column("cost_cents", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("products", sa.Column("shipping_cost_cents", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("orders", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("net_profit_cents", sa.Integer(), nullable=False, server_default="0"))

    # 5. OPC commission tables
    op.create_table(
        "promoters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE"),
        sa.Column("invite_code", sa.String(32), nullable=False),
        sa.Column("channel_center_id", sa.Integer(), sa.ForeignKey("promoters.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_promoters_user_id", "promoters", ["user_id"])
    op.create_index("ix_promoters_type", "promoters", ["type"])
    op.create_index("ix_promoters_invite_code", "promoters", ["invite_code"], unique=True)
    op.create_index("ix_promoters_channel_center_id", "promoters", ["channel_center_id"])

    op.create_table(
        "user_attributions",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("owner_promoter_id", sa.Integer(), sa.ForeignKey("promoters.id"), nullable=False),
        sa.Column("first_order_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_attributions_owner_promoter_id", "user_attributions", ["owner_promoter_id"])

    op.create_table(
        "monthly_tiers",
        sa.Column("promoter_id", sa.Integer(), sa.ForeignKey("promoters.id"), primary_key=True),
        sa.Column("stat_month", sa.String(7), primary_key=True),
        sa.Column("attributed_gmv", sa.Numeric(18, 2), nullable=False, server_default="0.00"),
        sa.Column("tier", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "commission_ledgers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("net_profit", sa.Numeric(18, 2), nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("tier_snapshot", sa.Integer(), nullable=True),
        sa.Column("manager_id", sa.Integer(), sa.ForeignKey("promoters.id"), nullable=True),
        sa.Column("channel_id", sa.Integer(), sa.ForeignKey("promoters.id"), nullable=True),
        sa.Column("channel_account_label", sa.String(40), nullable=False, server_default=""),
        sa.Column("platform_amt", sa.Numeric(18, 2), nullable=False),
        sa.Column("risk_amt", sa.Numeric(18, 2), nullable=False),
        sa.Column("manager_amt", sa.Numeric(18, 2), nullable=False),
        sa.Column("channel_amt", sa.Numeric(18, 2), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="settled"),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_commission_ledgers_order_id", "commission_ledgers", ["order_id"], unique=True)
    op.create_index("ix_commission_ledgers_manager_id", "commission_ledgers", ["manager_id"])
    op.create_index("ix_commission_ledgers_channel_id", "commission_ledgers", ["channel_id"])


def downgrade():
    op.drop_table("commission_ledgers")
    op.drop_table("monthly_tiers")
    op.drop_table("user_attributions")
    op.drop_table("promoters")

    op.drop_column("orders", "net_profit_cents")
    op.drop_column("orders", "completed_at")
    op.drop_column("products", "shipping_cost_cents")
    op.drop_column("products", "cost_cents")

    op.drop_index("uq_submissions_live_video", table_name="submissions")
    with op.batch_alter_table("submissions") as batch:
        batch.alter_column("video_url", existing_type=sa.String(1000), nullable=False)
    op.drop_column("submissions", "finder_nickname")
    op.drop_column("submissions", "submit_mode")
    op.create_index(
        "uq_submissions_live_video",
        "submissions",
        ["video_url"],
        unique=True,
        postgresql_where=sa.text("status <> 'rejected'"),
        sqlite_where=sa.text("status <> 'rejected'"),
    )

    op.drop_index("ix_events_is_regular", table_name="events")
    op.drop_column("events", "share_template")
    op.drop_column("events", "interactive_tag")
    op.drop_column("events", "topic_tag")
    op.drop_column("events", "is_regular")

    op.drop_index("ix_users_invite_code", table_name="users")
    op.drop_column("users", "invite_code")
