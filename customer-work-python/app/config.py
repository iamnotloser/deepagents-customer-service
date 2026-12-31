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
    ai_mode: str = os.getenv('AI_MODE', 'openai-compatible')
    support_token: str = os.getenv('SUPPORT_TOKEN', '')
    agent_ws_url: str = os.getenv('AGENT_WS_URL', 'ws://127.0.0.1:18100/ws/agent')
    attachment_dir: str = os.getenv(
        'ATTACHMENT_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'attachments')
    )
    avatar_dir: str = os.getenv(
        'AVATAR_DIR', str(Path(__file__).resolve().parent.parent / 'uploads' / 'avatars')
    )
    # 语义缓存默认关闭；开启还需要配置嵌入模型，否则客服对话不会读写缓存。
    semantic_cache_enabled: bool = os.getenv('SEMANTIC_CACHE_ENABLED', '').strip().lower() in ('1', 'true', 'yes')
    embedding_model: str = os.getenv('EMBEDDING_MODEL', '')
    semantic_cache_threshold: float = float(os.getenv('SEMANTIC_CACHE_THRESHOLD', '0.92'))
    semantic_cache_ttl_days: int = int(os.getenv('SEMANTIC_CACHE_TTL_DAYS', '7'))


settings = Settings()
