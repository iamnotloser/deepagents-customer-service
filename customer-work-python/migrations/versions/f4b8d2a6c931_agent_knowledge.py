"""Pin each agent's managed knowledge versions and retain retrieval metadata."""
from alembic import op
import sqlalchemy as sa

revision='f4b8d2a6c931'
down_revision='e3a6c9f2b710'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('agent_definitions',sa.Column('knowledge_bindings_json',sa.Text(),nullable=True))
    op.execute("UPDATE agent_definitions SET knowledge_bindings_json='[]'")
    with op.batch_alter_table('agent_definitions') as batch:
        batch.alter_column('knowledge_bindings_json',existing_type=sa.Text(),nullable=False)
    op.create_table('agent_knowledge_bindings',
        sa.Column('agent_id',sa.Integer(),sa.ForeignKey('agent_definitions.id'),primary_key=True),
        sa.Column('base_id',sa.Integer(),sa.ForeignKey('managed_knowledge_bases.id'),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('managed_knowledge_versions.id'),nullable=False))
    op.create_index('ix_agent_knowledge_bindings_base_id','agent_knowledge_bindings',['base_id'])
    op.create_index('ix_agent_knowledge_bindings_version_id','agent_knowledge_bindings',['version_id'])
    op.create_table('knowledge_retrieval_observations',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('agent_id',sa.Integer(),nullable=False),
        sa.Column('agent_revision',sa.Integer(),nullable=False),sa.Column('user_id',sa.String(40),nullable=False),
        sa.Column('session_id',sa.String(40),nullable=False),sa.Column('message_id',sa.String(40),nullable=False),
        sa.Column('status',sa.String(20),nullable=False),sa.Column('hit_count',sa.Integer(),nullable=False),
        sa.Column('target_count',sa.Integer(),nullable=False),sa.Column('versions_json',sa.Text(),nullable=False),
        sa.Column('references_json',sa.Text(),nullable=False),
        sa.Column('error_code',sa.String(40),nullable=True),sa.Column('started_at_ms',sa.BigInteger(),nullable=False),
        sa.Column('finished_at_ms',sa.BigInteger(),nullable=False))
    for name in ('agent_id','message_id','started_at_ms'):
        op.create_index('ix_knowledge_retrieval_observations_'+name,'knowledge_retrieval_observations',[name])


def downgrade():
    op.drop_table('knowledge_retrieval_observations')
    op.drop_table('agent_knowledge_bindings')
    with op.batch_alter_table('agent_definitions') as batch:
        batch.drop_column('knowledge_bindings_json')
