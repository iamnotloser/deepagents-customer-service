"""Persist managed PUSH knowledge sources and immutable snapshots.

Revision ID: a9f0bc41d822
Revises: e45c2a918f30
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT

revision = 'a9f0bc41d822'
down_revision = 'e45c2a918f30'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('managed_knowledge_bases',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('name', sa.String(128), nullable=False), sa.Column('status', sa.Integer(), nullable=False),
        sa.Column('creation_key', sa.String(64), nullable=False), sa.Column('creation_hash', sa.String(64), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False), sa.Column('updated_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False))
    op.create_index('ix_managed_knowledge_bases_creation_key', 'managed_knowledge_bases', ['creation_key'], unique=True)
    op.create_table('managed_knowledge_sources',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('base_id', sa.Integer(), sa.ForeignKey('managed_knowledge_bases.id'), nullable=False),
        sa.Column('code', sa.String(128), nullable=False), sa.Column('name', sa.String(128), nullable=False),
        sa.Column('creation_key', sa.String(64), nullable=False), sa.Column('creation_hash', sa.String(64), nullable=False),
        sa.Column('status', sa.Integer(), nullable=False), sa.Column('acl_json', sa.Text(), nullable=False),
        sa.Column('freshness_sla_minutes', sa.Integer(), nullable=False), sa.Column('quality_threshold', sa.Numeric(5, 4), nullable=False),
        sa.Column('checkpoint', sa.String(512), nullable=True), sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('last_success_at_ms', sa.BigInteger(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False), sa.Column('updated_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('base_id', 'code', name='uq_knowledge_source_code'))
    op.create_index('ix_managed_knowledge_sources_base_id', 'managed_knowledge_sources', ['base_id'])
    op.create_index('ix_managed_knowledge_sources_creation_key', 'managed_knowledge_sources', ['creation_key'], unique=True)
    op.create_table('managed_knowledge_documents',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('managed_knowledge_sources.id'), nullable=False),
        sa.Column('external_id', sa.String(512), nullable=False), sa.Column('external_key', sa.String(64), nullable=False),
        sa.Column('current_revision_id', sa.Integer(), nullable=True),
        sa.Column('deleted', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('source_id', 'external_key', name='uq_knowledge_document_external'))
    op.create_index('ix_managed_knowledge_documents_source_id', 'managed_knowledge_documents', ['source_id'])
    op.create_table('managed_knowledge_revisions',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('managed_knowledge_documents.id'), nullable=False),
        sa.Column('parent_revision_id', sa.Integer(), nullable=True), sa.Column('operation', sa.String(10), nullable=False),
        sa.Column('title', sa.String(512), nullable=True), sa.Column('content', sa.Text().with_variant(LONGTEXT(), 'mysql'), nullable=True),
        sa.Column('content_hash', sa.String(64), nullable=True), sa.Column('source_uri', sa.String(2048), nullable=True),
        sa.Column('source_version', sa.String(255), nullable=True), sa.Column('acl_json', sa.Text(), nullable=False),
        sa.Column('source_updated_at', sa.String(40), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_managed_knowledge_revisions_document_id', 'managed_knowledge_revisions', ['document_id'])
    op.create_table('managed_knowledge_versions',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('base_id', sa.Integer(), sa.ForeignKey('managed_knowledge_bases.id'), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False), sa.Column('snapshot_hash', sa.String(64), nullable=False),
        sa.Column('document_count', sa.Integer(), nullable=False), sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('base_id', 'version_no', name='uq_knowledge_base_version'))
    op.create_index('ix_managed_knowledge_versions_base_id', 'managed_knowledge_versions', ['base_id'])
    op.create_table('managed_knowledge_version_documents',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('managed_knowledge_versions.id'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('managed_knowledge_documents.id'), nullable=False),
        sa.Column('revision_id', sa.Integer(), sa.ForeignKey('managed_knowledge_revisions.id'), nullable=False),
        sa.UniqueConstraint('version_id', 'document_id', name='uq_knowledge_version_document'))
    op.create_index('ix_managed_knowledge_version_documents_version_id', 'managed_knowledge_version_documents', ['version_id'])
    op.create_table('managed_knowledge_sync_runs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('managed_knowledge_sources.id'), nullable=False),
        sa.Column('request_id', sa.String(128), nullable=False), sa.Column('request_key', sa.String(64), nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('checkpoint_before', sa.String(512), nullable=True), sa.Column('checkpoint_after', sa.String(512), nullable=False),
        sa.Column('full_snapshot', sa.Boolean(), nullable=False), sa.Column('received_count', sa.Integer(), nullable=False),
        sa.Column('upserted_count', sa.Integer(), nullable=False), sa.Column('deleted_count', sa.Integer(), nullable=False),
        sa.Column('unchanged_count', sa.Integer(), nullable=False),
        sa.Column('active_document_count', sa.Integer(), nullable=False), sa.Column('duplicate_content_count', sa.Integer(), nullable=False),
        sa.Column('quality_score', sa.Numeric(5, 4), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('managed_knowledge_versions.id'), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('source_id', 'request_key', name='uq_knowledge_sync_request'))
    op.create_index('ix_managed_knowledge_sync_runs_source_id', 'managed_knowledge_sync_runs', ['source_id'])


def downgrade():
    for table in ('managed_knowledge_sync_runs', 'managed_knowledge_version_documents', 'managed_knowledge_versions',
                  'managed_knowledge_revisions', 'managed_knowledge_documents', 'managed_knowledge_sources',
                  'managed_knowledge_bases'):
        op.drop_table(table)
