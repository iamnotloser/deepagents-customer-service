"""Publish managed knowledge snapshots to the local customer search copy.

Revision ID: b3c7d2e5f410
Revises: a9f0bc41d822
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT

revision = 'b3c7d2e5f410'
down_revision = 'a9f0bc41d822'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('managed_knowledge_projections',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('base_id', sa.Integer(), sa.ForeignKey('managed_knowledge_bases.id'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('managed_knowledge_versions.id'), nullable=False),
        sa.Column('projected_document_count', sa.Integer(), nullable=False),
        sa.Column('skipped_document_count', sa.Integer(), nullable=False),
        sa.Column('projected_by', sa.String(64), nullable=False),
        sa.Column('projected_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False))
    op.create_index('ix_managed_knowledge_projections_base_id', 'managed_knowledge_projections', ['base_id'], unique=True)
    op.create_table('managed_knowledge_projection_documents',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('projection_id', sa.Integer(), sa.ForeignKey('managed_knowledge_projections.id'), nullable=False),
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('managed_knowledge_sources.id'), nullable=False),
        sa.Column('external_id', sa.String(512), nullable=False),
        sa.Column('revision_id', sa.Integer(), sa.ForeignKey('managed_knowledge_revisions.id'), nullable=False),
        sa.Column('title', sa.String(512), nullable=False),
        sa.Column('content', sa.Text().with_variant(LONGTEXT(), 'mysql'), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('source_name', sa.String(128), nullable=False),
        sa.UniqueConstraint('projection_id', 'revision_id', name='uq_knowledge_projection_revision'))
    op.create_index('ix_managed_knowledge_projection_documents_projection_id',
                    'managed_knowledge_projection_documents', ['projection_id'])


def downgrade():
    op.drop_table('managed_knowledge_projection_documents')
    op.drop_table('managed_knowledge_projections')
