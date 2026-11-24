"""WebSocket endpoint for real-time task execution status updates.

Clients connect to /ws/executions and receive JSON messages whenever
a task execution changes status (PENDING → RUNNING → COMPLETED/FAILED).
"""

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from loguru import logger

router = APIRouter()


# ---------------------------------------------------------------------------
# Connection manager (pub/sub hub)
# ---------------------------------------------------------------------------


class ConnectionManager:
    """Manages active WebSocket connections and broadcasts events."""

    def __init__(self) -> None:
        """Start with no connections and a lock around the connection list."""
        # Each entry binds a socket to the authenticated user id so execution
        # events can be routed to their owner instead of leaking across users.
        self._connections: list[tuple[WebSocket, int | None]] = []
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, user_id: int | None = None) -> None:
        """Accept the socket and add it to the broadcast list."""
        await ws.accept()
        async with self._lock:
            self._connections.append((ws, user_id))
        logger.debug(f"WebSocket connected, total={len(self._connections)}")

    async def disconnect(self, ws: WebSocket) -> None:
        """Remove the socket from the broadcast list."""
        async with self._lock:
            self._connections = [entry for entry in self._connections if entry[0] is not ws]
        logger.debug(f"WebSocket disconnected, total={len(self._connections)}")

    async def _send_to(
        self, targets: list[tuple[WebSocket, int | None]], message: dict[str, Any]
    ) -> None:
        payload = json.dumps(message, default=str)
        stale: list[WebSocket] = []

        async def _send(entry: tuple[WebSocket, int | None]) -> None:
            ws = entry[0]
            try:
                await asyncio.wait_for(ws.send_text(payload), timeout=_WS_SEND_TIMEOUT)
            except Exception as e:  # 一条断开的连接不能中断其余广播
                logger.debug(f"WebSocket send failed (stale connection): {e}")
                stale.append(ws)

        await asyncio.gather(*(_send(entry) for entry in targets))

        if stale:
            async with self._lock:
                stale_ids = {id(ws) for ws in stale}
                self._connections = [
                    entry for entry in self._connections if id(entry[0]) not in stale_ids
                ]

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Send a JSON message to all connected clients.

        The connection list is snapshotted under the lock, but all network
        sends happen outside it with a per-socket timeout. Holding the lock
        across every awaited ``send_text`` made one slow/stuck client block
        every other client (head-of-line blocking) and stall
        connect/disconnect (OCR websocket.py:52).
        """
        async with self._lock:
            if not self._connections:
                return
            targets = list(self._connections)
        await self._send_to(targets, message)

    async def send_to_user(self, user_id: int | None, message: dict[str, Any]) -> None:
        """Route one execution event to its owner's sockets only.

        Cross-user isolation (AC4-30): a user must never receive another
        user's execution status. When no owner is known the event is dropped
        rather than fanned out to every subscriber.
        """
        if user_id is None:
            return
        async with self._lock:
            targets = [entry for entry in self._connections if entry[1] == user_id]
        if targets:
            await self._send_to(targets, message)

    @property
    def active_count(self) -> int:
        """Return how many clients are connected right now."""
        return len(self._connections)


# Global singleton
ws_manager = ConnectionManager()

#: Per-client send budget during a broadcast so one blocked socket cannot
#: hold back delivery to every other subscriber.
_WS_SEND_TIMEOUT = 5.0


# ---------------------------------------------------------------------------
# Helper to broadcast from anywhere in the codebase
# ---------------------------------------------------------------------------


async def broadcast_execution_update(
    execution_id: str,
    task_id: int | None,
    status: str,
    *,
    operator_id: int | None = None,
    rows_before: int | None = None,
    rows_after: int | None = None,
    error_message: str | None = None,
    duration: float | None = None,
) -> None:
    """Route an execution status change to the owner's WebSocket clients.

    Events are delivered only to sockets authenticated as ``operator_id`` so
    one user cannot observe another user's executions (AC4-30). Scheduler-
    owned rows (``operator_id is None``) have no manual subscriber and are
    not fanned out globally.
    """
    await ws_manager.send_to_user(
        operator_id,
        {
            "type": "execution_update",
            "data": {
                "execution_id": execution_id,
                "task_id": task_id,
                "status": status,
                "rows_before": rows_before,
                "rows_after": rows_after,
                "error_message": error_message,
                "duration": duration,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        },
    )


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------


async def _authenticate_ws(ws: WebSocket) -> dict[str, Any] | None:
    """Validate token query param for WebSocket connections.

    Accepts ``/ws/executions?token=<jwt>``. Returns the decoded payload (with
    ``sub``) when valid, or None so the caller closes the socket.
    """
    token = ws.query_params.get("token")
    if not token:
        return None

    from opendata.core.security import verify_token
    from opendata.core.token_blacklist import token_blacklist

    if token_blacklist.is_revoked(token):
        return None

    payload = verify_token(token, token_type="access")  # nosec B106  # 类型标签，非密钥
    return payload


_WS_IDLE_TIMEOUT = 90  # seconds: disconnect if no client message received
_WS_PING_INTERVAL = 30  # seconds: server-side ping to keep connection alive


@router.websocket("/ws/executions")
async def execution_updates(ws: WebSocket) -> None:
    """WebSocket endpoint for real-time execution updates.

    Connect with a valid JWT token as query parameter:
    ``ws://host/ws/executions?token=<access_token>``

    Clients receive JSON messages:
    ```json
    {
      "type": "execution_update",
      "data": {
        "execution_id": "exec_20250225_...",
        "task_id": 42,
        "status": "running",
        "timestamp": "2025-02-25T12:00:00+00:00"
      }
    }
    ```

    The server sends ``{"type": "ping"}`` every 30 s. If the client sends
    nothing for 90 s the connection is closed to prevent zombie sockets.
    """
    # Authenticate before accepting
    payload = await _authenticate_ws(ws)
    if payload is None:
        await ws.close(code=4001, reason="Authentication required")
        return

    raw_sub = payload.get("sub")
    try:
        user_id = int(raw_sub) if isinstance(raw_sub, str | int) else None
    except (TypeError, ValueError):
        user_id = None

    await ws_manager.connect(ws, user_id)

    async def _server_ping() -> None:
        """Periodically send server-side ping to keep the connection alive."""
        try:
            while True:
                await asyncio.sleep(_WS_PING_INTERVAL)
                await ws.send_text(json.dumps({"type": "ping"}))
        except Exception as e:
            logger.debug("WebSocket ping loop ended: {}", e)

    ping_task = asyncio.create_task(_server_ping())
    try:
        while True:
            # Apply idle timeout: if client sends nothing within the window, disconnect
            data = await asyncio.wait_for(ws.receive_text(), timeout=_WS_IDLE_TIMEOUT)
            # Clients can send "ping" to keep alive
            if data.strip().lower() == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except TimeoutError:
        logger.debug("WebSocket idle timeout, closing connection")
        await ws.close(code=4002, reason="Idle timeout")
    except WebSocketDisconnect:
        # Normal client-initiated close; the finally block unregisters it.
        logger.debug("WebSocket client disconnected")
    except Exception as e:
        logger.debug(f"WebSocket error: {e}")
    finally:
        ping_task.cancel()
        await ws_manager.disconnect(ws)
