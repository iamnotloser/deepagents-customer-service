"""Customer invoice request idempotency key.

Revision ID: 7b64d2e901ab
Revises: df29c81a630b
"""
from alembic import op
import sqlalchemy as sa

revision = '7b64d2e901ab'
down_revision = 'df29c81a630b'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('invoice_requests', sa.Column('customer_request_key', sa.String(40), nullable=True))
    op.create_index('ix_invoice_requests_customer_request_key', 'invoice_requests', ['customer_request_key'], unique=True)


def downgrade():
    op.drop_index('ix_invoice_requests_customer_request_key', table_name='invoice_requests')
    op.drop_column('invoice_requests', 'customer_request_key')
