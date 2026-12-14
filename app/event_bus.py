import asyncio
import json
from typing import Any, Dict, Set
from fastapi import WebSocket


class EventBus:
    """In-memory WebSocket broadcaster for real-time Buyer/Ops synchronization."""

    def __init__(self) -> None:
        self._connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    async def broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        message = json.dumps({"type": event_type, "data": payload}, default=str)
        dead: Set[WebSocket] = set()
        async with self._lock:
            clients = list(self._connections)
        for ws in clients:
            try:
                # A slow or frozen browser tab must not hold up updates for everyone else.
                await asyncio.wait_for(ws.send_text(message), timeout=5.0)
            except Exception:
                dead.add(ws)
        if dead:
            async with self._lock:
                self._connections -= dead

    @property
    def client_count(self) -> int:
        return len(self._connections)


event_bus = EventBus()
