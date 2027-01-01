"""System tool registry.

Revision ID: e2b7c4a9d163
Revises: c5e2a8d9f310
"""
import time

from alembic import op
import sqlalchemy as sa

revision = 'e2b7c4a9d163'
down_revision = 'c5e2a8d9f310'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('system_tools',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tool_code', sa.String(64), nullable=False, unique=True),
        sa.Column('tool_name', sa.String(128), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    tools = sa.table('system_tools',
        sa.column('id', sa.Integer()), sa.column('tool_code', sa.String()),
        sa.column('tool_name', sa.String()), sa.column('description', sa.Text()),
        sa.column('enabled', sa.Boolean()), sa.column('remark', sa.Text()),
        sa.column('created_at_ms', sa.BigInteger()), sa.column('updated_at_ms', sa.BigInteger()))
    now = int(time.time() * 1000)
    op.bulk_insert(tools, [
        {'id': 1, 'tool_code': 'httpclient', 'tool_name': 'HTTP请求工具',
         'description': 'http请求工具', 'enabled': True, 'remark': 'http请求工具',
         'created_at_ms': now, 'updated_at_ms': now},
        {'id': 2, 'tool_code': 'devtoolbox', 'tool_name': '开发者工具箱',
         'description': '开发者常用本地工具集：JSON格式化/压缩/校验/转义/去转义/Unicode解码、时间戳转换、'
                        'Base64/URL/Hex编解码、哈希(HMAC)、UUID生成、AES加解密(CBC/ECB/CTR/GCM)、正则测试、'
                        'X.509证书/CSR解析、私钥与证书配对校验、cron表达式解析、JWT解析、文本比对、JSON/YAML/XML互转',
         'enabled': True,
         'remark': '纯本地计算，无外部依赖；注意 cert_match 需传入私钥明文、jwt_decode 可能传入令牌与签名密钥，'
                   '均会进入模型上下文与对话历史',
         'created_at_ms': now, 'updated_at_ms': now},
    ])


def downgrade():
    op.drop_table('system_tools')
