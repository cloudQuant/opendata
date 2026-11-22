"""Iter4 AC4-30 (partial): broadcast sends outside the lock with per-client timeout."""

from __future__ import annotations

import asyncio

from opendata.api.websocket import ConnectionManager


class _FakeWS:
    def __init__(self, *, slow: bool = False, fail: bool = False) -> None:
        self.sent: list[str] = []
        self._slow = slow
        self._fail = fail

    async def send_text(self, payload: str) -> None:
        if self._fail:
            raise ConnectionError("closed")
        if self._slow:
            await asyncio.sleep(0.2)
        self.sent.append(payload)


async def test_broadcast_reaches_all_healthy_clients():
    manager = ConnectionManager()
    a, b = _FakeWS(), _FakeWS()
    manager._connections.extend([a, b])

    await manager.broadcast({"hello": "world"})

    assert len(a.sent) == 1 and len(b.sent) == 1
    assert '"hello": "world"' in a.sent[0]


async def test_slow_client_does_not_block_fast_clients():
    manager = ConnectionManager()
    fast = _FakeWS()
    slow = _FakeWS(slow=True)
    manager._connections.extend([slow, fast])

    received_at: dict[str, float] = {}
    real_send = fast.send_text

    async def _stamp(payload: str) -> None:
        received_at["fast"] = asyncio.get_event_loop().time()
        await real_send(payload)

    fast.send_text = _stamp  # type: ignore[method-assign]

    start = asyncio.get_event_loop().time()
    await manager.broadcast({"x": 1})
    fast_delay = received_at["fast"] - start

    # The fast client is served well before the 0.2s slow client finishes
    # because sends run concurrently outside the hub lock.
    assert fast.sent
    assert fast_delay < 0.1


async def test_broken_connection_is_pruned():
    manager = ConnectionManager()
    healthy = _FakeWS()
    broken = _FakeWS(fail=True)
    manager._connections.extend([healthy, broken])

    await manager.broadcast({"x": 1})

    assert broken not in manager._connections
    assert healthy in manager._connections
