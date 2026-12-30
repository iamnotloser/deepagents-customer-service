"""Memory storage boundary; consent remains a service-level responsibility."""
from typing import Protocol

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import UserMemory


class MemoryStore(Protocol):
    def list(self, db: Session, user_id: str, limit: int) -> list[UserMemory]: ...
    def add(self, db: Session, user_id: str, content: str, timestamp: int) -> UserMemory: ...
    def forget(self, db: Session, user_id: str, content: str) -> int: ...
    def clear(self, db: Session, user_id: str) -> int: ...


class DatabaseMemoryStore:
    def list(self, db: Session, user_id: str, limit: int) -> list[UserMemory]:
        return list(db.scalars(select(UserMemory).where(UserMemory.user_id == user_id).order_by(UserMemory.id.desc()).limit(limit)).all())

    def add(self, db: Session, user_id: str, content: str, timestamp: int) -> UserMemory:
        item = UserMemory(user_id=user_id, content=content, created_at_ms=timestamp)
        db.add(item)
        return item

    def forget(self, db: Session, user_id: str, content: str) -> int:
        return db.execute(delete(UserMemory).where(UserMemory.user_id == user_id, UserMemory.content == content)).rowcount

    def clear(self, db: Session, user_id: str) -> int:
        return db.execute(delete(UserMemory).where(UserMemory.user_id == user_id)).rowcount


# Mem0 is deliberately not configured yet: deletion, consent, isolation, provider
# compatibility, and cross-store failure semantics must be verified first.
memory_store: MemoryStore = DatabaseMemoryStore()
