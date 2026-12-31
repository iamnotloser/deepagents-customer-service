"""Record actual model calls without prompts, answers, credentials or prices.

Revision ID: 9f2d610b84ac
Revises: e1a047c2f56b
"""
from alembic import op
import sqlalchemy as sa

revision = '9f2d610b84ac'
down_revision = 'e1a047c2f56b'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('model_call_observations',
        sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('session_id', sa.String(40), sa.ForeignKey('tickets.session_id'), nullable=False),
        sa.Column('message_id', sa.String(40), sa.ForeignKey('messages.message_id'), nullable=False),
        sa.Column('model_name', sa.String(128), nullable=False),
        sa.Column('started_at_ms', sa.BigInteger, nullable=False),
        sa.Column('finished_at_ms', sa.BigInteger, nullable=True),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('input_tokens', sa.Integer, nullable=True),
        sa.Column('output_tokens', sa.Integer, nullable=True),
        sa.Column('total_tokens', sa.Integer, nullable=True))
    op.create_index('ix_model_call_observations_session_id', 'model_call_observations', ['session_id'])
    op.create_index('ix_model_call_observations_message_id', 'model_call_observations', ['message_id'])
    op.create_index('ix_model_call_observations_started_at_ms', 'model_call_observations', ['started_at_ms'])


def downgrade():
    op.drop_table('model_call_observations')
