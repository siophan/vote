"""orders: logistics_type / express_company / shipping_report_error for 发货信息上报

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('logistics_type', sa.Integer(), nullable=True))
    op.add_column('orders', sa.Column('express_company', sa.String(length=16), nullable=True))
    op.add_column('orders', sa.Column('shipping_report_error', sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column('orders', 'shipping_report_error')
    op.drop_column('orders', 'express_company')
    op.drop_column('orders', 'logistics_type')
