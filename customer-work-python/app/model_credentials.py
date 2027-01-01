"""Fernet protects stored API keys; no key material is returned by management APIs."""
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from .config import settings


def cipher(*, create: bool = False) -> Fernet:
    configured = settings.model_config_encryption_key.strip()
    try:
        if configured:
            key = configured.encode('ascii')
        else:
            path = Path(settings.model_config_key_file)
            if create:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Creation is only called inside the database's configuration write lock.
                try:
                    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    pass
                else:
                    with os.fdopen(descriptor, 'wb') as output:
                        output.write(Fernet.generate_key())
                        output.flush()
                        os.fsync(output.fileno())
            key = path.read_bytes().strip()
        return Fernet(key)
    except (OSError, ValueError, UnicodeError):
        raise HTTPException(503, '模型密钥存储不可用，请检查加密密钥配置与文件权限') from None


def encrypt(secret: str, *, create: bool = False) -> str:
    return cipher(create=create).encrypt(secret.encode('utf-8')).decode('ascii')


def decrypt(value: str) -> str:
    try:
        return cipher().decrypt(value.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, UnicodeError):
        raise HTTPException(503, '模型密钥无法解密，请恢复原加密密钥或重新录入 API Key') from None
