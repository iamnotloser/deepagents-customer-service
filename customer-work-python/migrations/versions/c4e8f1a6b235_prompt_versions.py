"""Record runtime effective customer system prompt versions.

Revision ID: c4e8f1a6b235
Revises: b3c7d2e5f410
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT

revision = 'c4e8f1a6b235'
down_revision = 'b3c7d2e5f410'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('prompt_version_records',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('fingerprint', sa.String(16), nullable=False),
        sa.Column('content', sa.Text().with_variant(LONGTEXT(), 'mysql'), nullable=False),
        sa.Column('length', sa.Integer(), nullable=False),
        sa.Column('captured_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_prompt_version_records_fingerprint', 'prompt_version_records', ['fingerprint'], unique=True)


def downgrade():
    op.drop_table('prompt_version_records')
