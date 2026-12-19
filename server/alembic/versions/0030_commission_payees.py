"""Separate statement recipients and preserve the bill for each posting leg."""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

BILLS = "commission_bills"
POSTINGS = "commission_postings"
LEGS = ("manager", "channel")


def upgrade():
    conn = op.get_bind()
    for leg in LEGS:
        key = leg + "_bill_id"
        op.add_column(POSTINGS, sa.Column(key, sa.Integer, sa.ForeignKey(BILLS + ".id")))
        op.create_index("ix_commission_postings_" + key, POSTINGS, [key])
        # The old schema guaranteed exactly one bill per promoter and month.
        conn.execute(sa.text(f"""
            UPDATE commission_postings AS p SET {key} = b.id FROM commission_bills AS b
            WHERE p.period = b.period AND p.{leg}_id = b.promoter_id
        """))
        if conn.scalar(sa.text(f"""SELECT count(*) FROM commission_postings
                WHERE {leg}_id IS NOT NULL AND {key} IS NULL""")):
            raise RuntimeError("Unmatched commission postings. Reconcile before upgrading.")
    old = next(c["name"] for c in sa.inspect(conn).get_unique_constraints(BILLS)
               if c["column_names"] == ["promoter_id", "period"])
    op.drop_constraint(old, BILLS, type_="unique")
    op.create_unique_constraint("uq_commission_payee_period", BILLS, ["promoter_id", "owner_user_id", "period"])
    op.create_index("uq_commission_unassigned_period", BILLS, ["promoter_id", "period"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NULL"))


def downgrade():
    # Fail without deleting data if a month has already split across members.
    op.create_unique_constraint("commission_bills_promoter_id_period_key", BILLS, ["promoter_id", "period"])
    op.drop_index("uq_commission_unassigned_period", table_name=BILLS)
    op.drop_constraint("uq_commission_payee_period", BILLS, type_="unique")
    for leg in LEGS:
        op.drop_column(POSTINGS, leg + "_bill_id")
