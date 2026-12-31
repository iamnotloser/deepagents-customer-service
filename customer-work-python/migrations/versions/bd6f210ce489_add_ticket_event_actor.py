"""Keep the authenticated operator identity with ticket events.

Revision ID: bd6f210ce489
Revises: a47c90e3b128
"""
from alembic import op
import sqlalchemy as sa

revision = 'bd6f210ce489'
down_revision = 'a47c90e3b128'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ticket_events', sa.Column('actor_id', sa.String(80), nullable=True))


def downgrade():
    op.drop_column('ticket_events', 'actor_id')
