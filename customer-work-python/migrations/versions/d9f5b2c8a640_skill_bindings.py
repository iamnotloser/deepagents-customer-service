"""Freeze Skill versions when saving/publishing agents, with FK reference protection."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'd9f5b2c8a640'
down_revision = 'c8e4f1a7d932'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name == 'mysql':
        for table in ('skill_files', 'skill_version_files'):
            op.alter_column(table, 'content', existing_type=sa.LargeBinary(), type_=mysql.LONGBLOB(), existing_nullable=True)
    op.add_column('agent_definitions', sa.Column('skill_bindings_json', sa.Text(), nullable=True))
    op.execute("UPDATE agent_definitions SET skill_bindings_json='[]'")
    with op.batch_alter_table('agent_definitions') as batch:
        batch.alter_column('skill_bindings_json', existing_type=sa.Text(), nullable=False)
    op.create_table('agent_skill_bindings',
        sa.Column('agent_id', sa.Integer(), sa.ForeignKey('agent_definitions.id'), primary_key=True),
        sa.Column('skill_id', sa.Integer(), sa.ForeignKey('skills.id'), primary_key=True),
        sa.Column('skill_version_id', sa.Integer(), sa.ForeignKey('skill_versions.id'), nullable=False))
    op.create_index('ix_agent_skill_bindings_skill_id', 'agent_skill_bindings', ['skill_id'])
    op.create_index('ix_agent_skill_bindings_skill_version_id', 'agent_skill_bindings', ['skill_version_id'])


def downgrade():
    if op.get_bind().dialect.name == 'mysql':
        for table in ('skill_files', 'skill_version_files'):
            count = op.get_bind().execute(sa.text(f'SELECT COUNT(*) FROM {table} WHERE OCTET_LENGTH(content)>65535')).scalar()
            if count:
                raise RuntimeError('Cannot narrow Skill binary columns while large files remain; back up and remove them before downgrade')
    op.drop_table('agent_skill_bindings')
    with op.batch_alter_table('agent_definitions') as batch:
        batch.drop_column('skill_bindings_json')
    if op.get_bind().dialect.name == 'mysql':
        for table in ('skill_files', 'skill_version_files'):
            op.alter_column(table, 'content', existing_type=mysql.LONGBLOB(), type_=sa.LargeBinary(), existing_nullable=True)
