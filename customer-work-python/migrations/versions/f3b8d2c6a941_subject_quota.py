"""Subject quota levels, hits and account bindings.

Revision ID: f3b8d2c6a941
Revises: e7a2b4c9d158
"""
import time

from alembic import op
import sqlalchemy as sa

revision = 'f3b8d2c6a941'
down_revision = 'e7a2b4c9d158'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('subject_quota_levels',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('level_code', sa.String(64), nullable=False),
        sa.Column('level_name', sa.String(128), nullable=False),
        sa.Column('subject_type', sa.String(32), nullable=False),
        sa.Column('window_seconds', sa.Integer(), nullable=False),
        sa.Column('token_limit', sa.BigInteger(), nullable=False),
        sa.Column('request_limit', sa.Integer(), nullable=False),
        sa.Column('exceed_action', sa.String(16), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('remark', sa.String(255), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_subject_quota_levels_level_code', 'subject_quota_levels',
                    ['level_code'], unique=True)
    op.create_table('subject_quota_hits',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('subject_type', sa.String(32), nullable=False),
        sa.Column('subject_id', sa.String(128), nullable=False),
        sa.Column('level_code', sa.String(64), nullable=True),
        sa.Column('limit_kind', sa.String(16), nullable=False),
        sa.Column('used', sa.BigInteger(), nullable=False),
        sa.Column('limit_value', sa.BigInteger(), nullable=False),
        sa.Column('window_seconds', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('resource', sa.String(255), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_subject_quota_hits_created_at_ms', 'subject_quota_hits', ['created_at_ms'])
    op.add_column('users', sa.Column('level_code', sa.String(64), nullable=True))
    op.add_column('admin_accounts', sa.Column('level_code', sa.String(64), nullable=True))

    # 出厂档位与 Java 基线 V4/V5 种子保持一致；可在后台直接修改。
    timestamp = int(time.time() * 1000)
    levels = sa.table('subject_quota_levels',
        sa.column('level_code', sa.String), sa.column('level_name', sa.String),
        sa.column('subject_type', sa.String), sa.column('window_seconds', sa.Integer),
        sa.column('token_limit', sa.BigInteger), sa.column('request_limit', sa.Integer),
        sa.column('exceed_action', sa.String), sa.column('enabled', sa.Boolean),
        sa.column('remark', sa.String), sa.column('created_at_ms', sa.BigInteger),
        sa.column('updated_at_ms', sa.BigInteger))
    op.bulk_insert(levels, [
        {'level_code': 'free', 'level_name': '免费用户', 'subject_type': 'USER',
         'window_seconds': 1800, 'token_limit': 50000, 'request_limit': 100,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '注册用户默认档',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'vip', 'level_name': 'VIP用户', 'subject_type': 'USER',
         'window_seconds': 1800, 'token_limit': 200000, 'request_limit': 300,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '付费用户',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'svip', 'level_name': 'SVIP用户', 'subject_type': 'USER',
         'window_seconds': 1800, 'token_limit': 1000000, 'request_limit': 1000,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '高级付费用户',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'anonymous', 'level_name': '匿名访客', 'subject_type': 'IP',
         'window_seconds': 1800, 'token_limit': 10000, 'request_limit': 20,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '未登录，按来源IP计',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'api-key', 'level_name': '接入方', 'subject_type': 'API_KEY',
         'window_seconds': 3600, 'token_limit': 1000000, 'request_limit': 2000,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '服务端接入，按Key指纹计',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'admin-default', 'level_name': '后台用户', 'subject_type': 'ADMIN_USER',
         'window_seconds': 3600, 'token_limit': 2000000, 'request_limit': 200,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '后台登录用户默认档',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
        {'level_code': 'admin-power', 'level_name': '后台高配', 'subject_type': 'ADMIN_USER',
         'window_seconds': 3600, 'token_limit': 10000000, 'request_limit': 1000,
         'exceed_action': 'BLOCK', 'enabled': True, 'remark': '给需要跑大批量调试的账号单独提档',
         'created_at_ms': timestamp, 'updated_at_ms': timestamp},
    ])


def downgrade():
    op.drop_column('admin_accounts', 'level_code')
    op.drop_column('users', 'level_code')
    op.drop_table('subject_quota_hits')
    op.drop_table('subject_quota_levels')
