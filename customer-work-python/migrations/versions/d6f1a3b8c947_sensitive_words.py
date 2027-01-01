"""Local sensitive word dictionary and hit logs.

Revision ID: d6f1a3b8c947
Revises: c4e8f1a6b235
"""
from alembic import op
import sqlalchemy as sa

revision = 'd6f1a3b8c947'
down_revision = 'c4e8f1a6b235'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('sensitive_words',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('word', sa.String(128), nullable=False),
        sa.Column('category', sa.String(32), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_sensitive_words_word', 'sensitive_words', ['word'], unique=True)
    op.create_table('sensitive_word_hit_logs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('direction', sa.String(16), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('words_json', sa.Text(), nullable=False),
        sa.Column('words_text', sa.String(1024), nullable=False),
        sa.Column('categories_json', sa.Text(), nullable=False),
        sa.Column('hit_count', sa.Integer(), nullable=False),
        sa.Column('agent_name', sa.String(64), nullable=True),
        sa.Column('session_id', sa.String(40), nullable=True),
        sa.Column('user_id', sa.String(64), nullable=True),
        sa.Column('snippet', sa.String(512), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_sensitive_word_hit_logs_created_at_ms', 'sensitive_word_hit_logs',
                    ['created_at_ms'])


def downgrade():
    op.drop_table('sensitive_word_hit_logs')
    op.drop_table('sensitive_words')
