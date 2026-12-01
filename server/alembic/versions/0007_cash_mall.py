"""cash mall: cash products, payments, app settings

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'app_settings',
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('key', name=op.f('pk_app_settings')),
    )

    op.add_column('products', sa.Column('cash_price', sa.Integer(), server_default='0', nullable=False))
    op.add_column('products', sa.Column('max_deduct_cash', sa.Integer(), server_default='0', nullable=False))
    op.create_check_constraint(op.f('ck_products_cash_price_non_negative'), 'products', 'cash_price >= 0')
    op.create_check_constraint(op.f('ck_products_max_deduct_non_negative'), 'products', 'max_deduct_cash >= 0')
    op.create_check_constraint(op.f('ck_products_max_deduct_lt_cash_price'), 'products',
                               'cash_price = 0 OR max_deduct_cash < cash_price')

    for col in ('cash_total', 'deduct_cash', 'deduct_flowers', 'pay_amount'):
        op.add_column('orders', sa.Column(col, sa.Integer(), server_default='0', nullable=False))
    op.add_column('orders', sa.Column('flower_rate', sa.Integer(), nullable=True))
    op.add_column('orders', sa.Column('out_trade_no', sa.String(length=32), nullable=True))
    op.add_column('orders', sa.Column('transaction_id', sa.String(length=64), nullable=True))
    op.add_column('orders', sa.Column('prepay_id', sa.String(length=64), nullable=True))
    for col in ('prepay_at', 'paid_at', 'expire_at', 'closed_at', 'refunded_at'):
        op.add_column('orders', sa.Column(col, sa.DateTime(timezone=True), nullable=True))
    op.add_column('orders', sa.Column('shipping_reported', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_unique_constraint(op.f('uq_orders_out_trade_no'), 'orders', ['out_trade_no'])

    op.create_table(
        'payments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('out_no', sa.String(length=64), nullable=False),
        sa.Column('amount', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('wx_id', sa.String(length=64), nullable=True),
        sa.Column('notify_raw', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], name=op.f('fk_payments_order_id_orders')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_payments')),
        sa.UniqueConstraint('out_no', name=op.f('uq_payments_out_no')),
    )
    op.create_index(op.f('ix_payments_order_id'), 'payments', ['order_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_payments_order_id'), table_name='payments')
    op.drop_table('payments')

    op.drop_constraint(op.f('uq_orders_out_trade_no'), 'orders', type_='unique')
    for col in ('shipping_reported', 'refunded_at', 'closed_at', 'expire_at', 'paid_at', 'prepay_at',
                'prepay_id', 'transaction_id', 'out_trade_no', 'flower_rate',
                'pay_amount', 'deduct_flowers', 'deduct_cash', 'cash_total'):
        op.drop_column('orders', col)

    op.drop_constraint(op.f('ck_products_max_deduct_lt_cash_price'), 'products', type_='check')
    op.drop_constraint(op.f('ck_products_max_deduct_non_negative'), 'products', type_='check')
    op.drop_constraint(op.f('ck_products_cash_price_non_negative'), 'products', type_='check')
    op.drop_column('products', 'max_deduct_cash')
    op.drop_column('products', 'cash_price')

    op.drop_table('app_settings')
