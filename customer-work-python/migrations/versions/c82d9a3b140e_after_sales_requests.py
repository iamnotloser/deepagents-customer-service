"""Add after-sales and invoice request stores.

Revision ID: c82d9a3b140e
Revises: bd6f210ce489
"""
from alembic import op
import sqlalchemy as sa

revision = 'c82d9a3b140e'
down_revision = 'bd6f210ce489'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('after_sales_requests',
        sa.Column('refund_no', sa.String(40), primary_key=True),
        sa.Column('order_id', sa.String(40), sa.ForeignKey('demo_orders.id'), nullable=False),
        sa.Column('type', sa.String(20), nullable=False), sa.Column('status', sa.String(20), nullable=False),
        sa.Column('amount', sa.String(30)), sa.Column('reason', sa.Text()), sa.Column('new_spec', sa.String(200)),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False), sa.Column('operator', sa.String(80)),
        sa.Column('handle_note', sa.String(500)), sa.Column('handled_at_ms', sa.BigInteger(), nullable=False))
    for name in ('order_id', 'type', 'status'):
        op.create_index(f'ix_after_sales_requests_{name}', 'after_sales_requests', [name])
    op.create_table('invoice_requests',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('order_id', sa.String(40), sa.ForeignKey('demo_orders.id'), nullable=False),
        sa.Column('invoice_title', sa.String(200)), sa.Column('status', sa.String(20), nullable=False),
        sa.Column('invoice_no', sa.String(64)), sa.Column('operator', sa.String(80)),
        sa.Column('handle_note', sa.String(500)), sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('handled_at_ms', sa.BigInteger(), nullable=False))
    for name in ('order_id', 'status'):
        op.create_index(f'ix_invoice_requests_{name}', 'invoice_requests', [name])


def downgrade():
    op.drop_table('invoice_requests')
    op.drop_table('after_sales_requests')
