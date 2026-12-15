"""Add work operations without rewriting any historical submissions."""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("work_controls",
        sa.Column("work_id", sa.Integer, sa.ForeignKey("submissions.id"), primary_key=True),
        *(sa.Column(key, sa.Boolean, nullable=False) for key in ("hidden","recycled","homepage","popular","broken")),
        sa.Column("tag", sa.String(40), nullable=False),
        sa.Column("history", sa.JSON, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False))
    op.create_table("work_prizes",
        sa.Column("work_id", sa.Integer, sa.ForeignKey("submissions.id"), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("prize", sa.String(120), nullable=False),
        sa.Column("certificate", sa.String(120), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("issued_at", sa.DateTime(timezone=True)),
        sa.Column("receipt", sa.String(200), nullable=False))


def downgrade():
    op.drop_table("work_prizes")
    op.drop_table("work_controls")
