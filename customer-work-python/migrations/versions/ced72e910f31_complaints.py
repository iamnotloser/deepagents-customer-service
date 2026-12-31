"""Persist customer complaints and human resolutions.

Revision ID: ced72e910f31
Revises: 117aa2a30b91
"""
from alembic import op
import sqlalchemy as sa

revision = 'ced72e910f31'
down_revision = '117aa2a30b91'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('complaints',
        sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('user_id', sa.String(40), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('session_id', sa.String(40), sa.ForeignKey('tickets.session_id'), nullable=False),
        sa.Column('message_id', sa.String(40), sa.ForeignKey('messages.message_id'), nullable=False, unique=True),
        sa.Column('order_id', sa.String(40), sa.ForeignKey('demo_orders.id'), nullable=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('handled_at_ms', sa.BigInteger(), nullable=True),
        sa.Column('handled_by', sa.String(40), nullable=True),
        sa.Column('resolution', sa.Text(), nullable=True))
    op.create_index('ix_complaints_user_id', 'complaints', ['user_id'])
    op.create_index('ix_complaints_session_id', 'complaints', ['session_id'])
    op.create_index('ix_complaints_status', 'complaints', ['status'])


def downgrade():
    op.drop_table('complaints')
