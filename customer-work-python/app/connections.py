"""Single-process local WebSocket delivery; persistence remains authoritative."""
from collections import defaultdict

from fastapi import WebSocket

connections: dict[str, set[WebSocket]] = defaultdict(set)


async def publish(user_id: str, frame: dict) -> None:
    for ws in list(connections.get(user_id, ())):
        try:
            await ws.send_json(frame)
        except (RuntimeError, OSError):
            connections[user_id].discard(ws)
