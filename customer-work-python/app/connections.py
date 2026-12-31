"""Single-process local WebSocket delivery; persistence remains authoritative."""
from collections import defaultdict

from fastapi import HTTPException, WebSocket
from sqlalchemy.exc import SQLAlchemyError

connections: dict[str, set[WebSocket]] = defaultdict(set)
agent_connections: dict[WebSocket, str] = {}


async def publish(user_id: str, frame: dict) -> None:
    for ws in list(connections.get(user_id, ())):
        try:
            await ws.send_json(frame)
        except (RuntimeError, OSError):
            connections[user_id].discard(ws)


async def publish_agents(frame: dict) -> None:
    # Recheck identity and permissions before every delivery, including after revocation.
    from .admin_security import agent_from_ws_token
    from .db import SessionLocal

    for ws, token in list(agent_connections.items()):
        try:
            with SessionLocal() as db:
                agent_from_ws_token(db, token)
            await ws.send_json(frame)
        except HTTPException:
            agent_connections.pop(ws, None)
            try:
                await ws.close(code=1008)
            except (RuntimeError, OSError):
                pass
        except SQLAlchemyError:
            # Fail closed and force a reconnect/reload if identity cannot be revalidated.
            agent_connections.pop(ws, None)
            try:
                await ws.close(code=1011)
            except (RuntimeError, OSError):
                pass
        except (RuntimeError, OSError):
            agent_connections.pop(ws, None)


async def publish_to_all(user_id: str, frame: dict) -> None:
    await publish(user_id, frame)
    await publish_agents(frame)
