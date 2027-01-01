"""Skills and immutable skill versions.

Revision ID: f4c8a2d6e731
Revises: e2b7c4a9d163
"""
from alembic import op
import sqlalchemy as sa

revision = 'f4c8a2d6e731'
down_revision = 'e2b7c4a9d163'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('skills',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('skill_name', sa.String(64), nullable=False),
        sa.Column('skill_code', sa.String(64), nullable=False, unique=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('description', sa.String(255), nullable=True),
        sa.Column('status', sa.Boolean(), nullable=False),
        sa.Column('current_version_id', sa.Integer(), nullable=True),
        sa.Column('latest_version_no', sa.Integer(), nullable=False),
        sa.Column('storage_targets', sa.String(64), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_table('skill_files',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('skill_id', sa.Integer(), sa.ForeignKey('skills.id'), nullable=False),
        sa.Column('file_path', sa.String(512), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=False),
        sa.Column('content', sa.LargeBinary(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_skill_files_skill_id', 'skill_files', ['skill_id'])
    op.create_table('skill_versions',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('skill_id', sa.Integer(), sa.ForeignKey('skills.id'), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('skill_name', sa.String(64), nullable=False),
        sa.Column('skill_code', sa.String(64), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('description', sa.String(255), nullable=True),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('change_note', sa.String(255), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('skill_id', 'version_no', name='uq_skill_version_no'))
    op.create_index('ix_skill_versions_skill_id', 'skill_versions', ['skill_id'])
    op.create_table('skill_version_files',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('skill_version_id', sa.Integer(), sa.ForeignKey('skill_versions.id'), nullable=False),
        sa.Column('file_path', sa.String(512), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=False),
        sa.Column('content', sa.LargeBinary(), nullable=True),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('skill_version_id', 'file_path', name='uq_skill_version_file_path'))
    op.create_index('ix_skill_version_files_skill_version_id', 'skill_version_files', ['skill_version_id'])


def downgrade():
    op.drop_table('skill_version_files')
    op.drop_table('skill_versions')
    op.drop_table('skill_files')
    op.drop_table('skills')
