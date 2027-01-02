import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / '.env')


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv('DATABASE_URL', 'sqlite:///./customer_work_dev.db')
    jwt_secret: str = os.getenv('JWT_SECRET', '')
    model: str = os.getenv('MODEL_NAME', '')
    model_base_url: str = os.getenv('MODEL_BASE_URL', '')
    model_api_key: str = os.getenv('MODEL_API_KEY', '')
    model_config_encryption_key: str = os.getenv('MODEL_CONFIG_ENCRYPTION_KEY', '')
    model_config_key_file: str = os.getenv('MODEL_CONFIG_KEY_FILE',
        str(Path(__file__).resolve().parent.parent / '.secrets' / 'model-config.key'))
    model_allow_private_network: bool = os.getenv('MODEL_ALLOW_PRIVATE_NETWORK', '').lower() in ('1', 'true', 'yes')
    mcp_allow_private_network: bool = os.getenv('MCP_ALLOW_PRIVATE_NETWORK', '').lower() in ('1', 'true', 'yes')
    system_tool_http_allowed_hosts: str = os.getenv('SYSTEM_TOOL_HTTP_ALLOWED_HOSTS', '')
    ai_mode: str = os.getenv('AI_MODE', 'openai-compatible')
    support_token: str = os.getenv('SUPPORT_TOKEN', '')
    agent_ws_url: str = os.getenv('AGENT_WS_URL', 'ws://127.0.0.1:18100/ws/agent')
    attachment_dir: str = os.getenv(
        'ATTACHMENT_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'attachments')
    )
    avatar_dir: str = os.getenv(
        'AVATAR_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'avatars')
    )
    login_image_dir: str = os.getenv(
        'LOGIN_IMAGE_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'login-images')
    )
    skill_storage_dir: str = os.getenv(
        'SKILL_STORAGE_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'skills')
    )
    # 保留配置兼容；语义缓存因隔离与意图校验未完成而暂停，配置不能启用。
    semantic_cache_enabled: bool = os.getenv('SEMANTIC_CACHE_ENABLED', '').strip().lower() in ('1', 'true', 'yes')
    embedding_model: str = os.getenv('EMBEDDING_MODEL', '')
    knowledge_embedding_enabled: bool = os.getenv('KNOWLEDGE_EMBEDDING_ENABLED', '').strip().lower() in ('1', 'true', 'yes')
    knowledge_embedding_base_url: str = os.getenv('KNOWLEDGE_EMBEDDING_BASE_URL', '')
    knowledge_embedding_api_key: str = os.getenv('KNOWLEDGE_EMBEDDING_API_KEY', '')
    knowledge_embedding_model: str = os.getenv('KNOWLEDGE_EMBEDDING_MODEL', '')
    knowledge_embedding_dimensions: int = int(os.getenv('KNOWLEDGE_EMBEDDING_DIMENSIONS', '1024'))
    knowledge_embedding_allow_private_network: bool = os.getenv('KNOWLEDGE_EMBEDDING_ALLOW_PRIVATE_NETWORK', '').strip().lower() in ('1', 'true', 'yes')
    semantic_cache_threshold: float = float(os.getenv('SEMANTIC_CACHE_THRESHOLD', '0.92'))
    semantic_cache_ttl_days: int = int(os.getenv('SEMANTIC_CACHE_TTL_DAYS', '7'))
    # 主体配额判定默认关闭，行为与引入前一致；分别控制客服端与后台用户入口。
    subject_quota_enabled: bool = os.getenv('SUBJECT_QUOTA_ENABLED', '').strip().lower() in ('1', 'true', 'yes')
    admin_subject_quota_enabled: bool = os.getenv('ADMIN_SUBJECT_QUOTA_ENABLED', '').strip().lower() in ('1', 'true', 'yes')


settings = Settings()
