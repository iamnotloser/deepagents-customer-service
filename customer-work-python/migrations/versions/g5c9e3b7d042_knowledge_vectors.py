"""Immutable, explicitly built knowledge vector indexes."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'g5c9e3b7d042'
down_revision = 'f4b8d2a6c931'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('knowledge_vector_indexes',
        sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('managed_knowledge_versions.id'),nullable=False),
        sa.Column('profile_hash',sa.String(64),nullable=False),sa.Column('profile_json',sa.Text(),nullable=False),
        sa.Column('snapshot_hash',sa.String(64),nullable=False),sa.Column('status',sa.String(16),nullable=False),
        sa.Column('run_id',sa.String(36),nullable=False),sa.Column('actor_id',sa.String(64),nullable=False),
        sa.Column('chunk_count',sa.Integer(),nullable=False),sa.Column('manifest_hash',sa.String(64),nullable=True),
        sa.Column('error_code',sa.String(40),nullable=True),sa.Column('started_at_ms',sa.BigInteger(),nullable=False),
        sa.Column('finished_at_ms',sa.BigInteger(),nullable=False),sa.UniqueConstraint('version_id','profile_hash'))
    op.create_index('ix_knowledge_vector_indexes_version_id','knowledge_vector_indexes',['version_id'])
    op.create_table('knowledge_vector_chunks',
        sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('index_id',sa.Integer(),sa.ForeignKey('knowledge_vector_indexes.id'),nullable=False),
        sa.Column('revision_id',sa.Integer(),sa.ForeignKey('managed_knowledge_revisions.id'),nullable=False),
        sa.Column('ordinal',sa.Integer(),nullable=False),sa.Column('content',sa.Text(),nullable=False),
        sa.Column('content_hash',sa.String(64),nullable=False),sa.Column('embedding_json',sa.Text().with_variant(mysql.LONGTEXT(),'mysql'),nullable=False),
        sa.Column('embedding_hash',sa.String(64),nullable=False),sa.UniqueConstraint('index_id','revision_id','ordinal'))
    for field in ('index_id','revision_id'):
        op.create_index('ix_knowledge_vector_chunks_'+field,'knowledge_vector_chunks',[field])
    with op.batch_alter_table('agent_knowledge_bindings') as batch:
        batch.add_column(sa.Column('index_id',sa.Integer(),nullable=True))
        batch.create_foreign_key('fk_agent_knowledge_index','knowledge_vector_indexes',['index_id'],['id'])
        batch.create_index('ix_agent_knowledge_bindings_index_id',['index_id'])


def downgrade():
    if op.get_bind().execute(sa.text('SELECT COUNT(*) FROM agent_knowledge_bindings WHERE index_id IS NOT NULL')).scalar():
        raise RuntimeError('Detach all vector knowledge bindings before downgrading this migration')
    with op.batch_alter_table('agent_knowledge_bindings') as batch:
        batch.drop_constraint('fk_agent_knowledge_index',type_='foreignkey')
        batch.drop_index('ix_agent_knowledge_bindings_index_id')
        batch.drop_column('index_id')
    op.drop_table('knowledge_vector_chunks')
    op.drop_table('knowledge_vector_indexes')
