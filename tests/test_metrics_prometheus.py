"""Iter4 AC4-27 regressions for the Prometheus metrics surface.

Covers:
- label keys containing ":" (legal in HTTP paths) no longer mis-parse (OCR metrics.py:62)
- Prometheus text labels are always rendered as comma-separated ``k="v"``
  with proper escaping, including the Redis multi-process path (OCR metrics.py:214)
- fire-and-forget Redis tasks keep a strong reference until done (RUF006)
- the Redis client is created once and cached, not leaked per call (OCR metrics.py:115)
"""

from __future__ import annotations

import asyncio

import pytest

from opendata.api import metrics as m


class _FakeAsyncRedis:
    """Minimal async redis stand-in supporting the operations metrics uses."""

    def __init__(self) -> None:
        self.store: dict[bytes, bytes] = {}
        self.client_count = 0

    async def incrbyfloat(self, key: str, amount: float) -> float:
        k = key.encode() if isinstance(key, str) else key
        current = float(self.store.get(k, b"0"))
        self.store[k] = str(current + amount).encode()
        return current + amount

    async def expire(self, key: str, ttl: int) -> bool:
        return True

    async def get(self, key: bytes | str) -> bytes | None:
        k = key.encode() if isinstance(key, str) else key
        return self.store.get(k)

    async def scan(self, cursor: int, match: str, count: int):
        keys = list(self.store.keys())
        return 0, keys


def test_local_metrics_handle_colon_in_path():
    collector = m._Metrics()
    collector.record_request("GET", "/v1/a:b", 200, 0.5)
    text = collector.to_prometheus()
    # The path with ":" must survive key round-trip and appear quoted correctly.
    assert 'path="/v1/a:b"' in text
    assert 'method="GET"' in text and 'status="200"' in text
    # No colon-joined, unquoted label fragment.
    assert "method=GET:" not in text


def test_prometheus_label_escaping():
    rendered = m._prometheus_labels({"a": 'he"llo', "b": "line\nbreak", "c": "back\\slash"})
    assert 'a="he\\"llo"' in rendered
    assert 'b="line\\nbreak"' in rendered
    assert 'c="back\\\\slash"' in rendered
    # sorted keys -> deterministic order
    assert rendered.index("a=") < rendered.index("b=") < rendered.index("c=")


async def test_spawn_keeps_strong_reference_until_done():
    completed = asyncio.Event()

    async def _job():
        await asyncio.sleep(0)
        completed.set()

    m._spawn_best_effort(_job())
    # A strong reference must be retained immediately (RUF006 guard).
    assert len(m._BACKGROUND_TASKS) >= 1

    await asyncio.wait_for(completed.wait(), timeout=2)
    # Allow the done callback to run and discard the task.
    await asyncio.sleep(0)
    assert completed.is_set()


def test_spawn_without_running_loop_closes_coroutine():
    async def _job():
        pytest.fail("must not run without a loop")

    coro = _job()
    # No running loop in this sync test: must not raise and must close the coro.
    m._spawn_best_effort(coro)
    with pytest.raises(RuntimeError):
        coro.send(None)


def test_redis_key_codec_round_trips_colon_values():
    labels = {"method": "GET", "path": "/v1/a:b", "status": "200"}
    suffix = m._RedisMetricsAggregator._encode_key("http_requests_total", labels)
    name, decoded = m._RedisMetricsAggregator._decode_key(suffix)
    assert name == "http_requests_total"
    assert decoded == labels


async def test_redis_client_is_cached_not_leaked():
    fake = _FakeAsyncRedis()
    agg = m._RedisMetricsAggregator(fake)
    # Injected client is returned as-is and cached path is not exercised.
    assert agg._get_redis() is fake

    # Lazy client construction happens once and is cached across calls.
    agg2 = m._RedisMetricsAggregator(None)
    created = []

    class _Module:
        @staticmethod
        def from_url(url):
            client = _FakeAsyncRedis()
            created.append(client)
            return client

    monkeypatch_redis = pytest.MonkeyPatch()
    import sys
    import types

    fake_module = types.ModuleType("redis.asyncio")
    fake_module.from_url = _Module.from_url
    monkeypatch_redis.setitem(sys.modules, "redis.asyncio", fake_module)
    monkeypatch_redis.setenv("REDIS_URL", "redis://localhost:6379/0")
    try:
        first = agg2._get_redis()
        second = agg2._get_redis()
        assert first is second is created[0]
        assert len(created) == 1
    finally:
        monkeypatch_redis.undo()


async def test_aggregated_metrics_render_valid_prometheus_labels():
    fake = _FakeAsyncRedis()
    agg = m._RedisMetricsAggregator(fake)
    labels = {"method": "GET", "path": "/v1/a:b", "status": "200"}
    await agg.increment_counter("http_requests_total", labels, 2.0)

    aggregated = await agg.get_aggregated_metrics()
    entries = aggregated["http_requests_total"]
    assert len(entries) == 1
    assert entries[0]["labels"] == labels
    assert entries[0]["value"] == 2.0

    # The endpoint must render valid quoted labels (the OCR HIGH regression).
    fragment = m._prometheus_labels(entries[0]["labels"])
    line = f"akshare_multiprocess_http_requests_total{{{fragment}}} {int(entries[0]['value'])}"
    expected = (
        'akshare_multiprocess_http_requests_total'
        '{method="GET",path="/v1/a:b",status="200"} 2'
    )
    assert line == expected
    # Every label value is quoted and colon inside a value does not split labels.
    assert 'path="/v1/a:b"' in line
