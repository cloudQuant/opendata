"""
Lightweight Prometheus-compatible metrics endpoint.

Exposes request counts, latency histograms, and task execution stats
in Prometheus text exposition format without requiring a heavy client library.

Supports multi-process aggregation via Redis when available.
"""

import asyncio
import os
import threading
import time
from collections import defaultdict
from collections.abc import Coroutine
from typing import Any

from fastapi import APIRouter, Response
from loguru import logger

router = APIRouter()

#: Internal field separator for metric keys. ``:`` is unsafe because HTTP route
#: paths can contain it (OCR metrics.py:62), which made ``rsplit(":", 2)``
#: mis-parse labels. The ASCII unit separator never appears in method/path/status.
_KEY_SEP = "\x1f"

#: Strong references to fire-and-forget Redis tasks so the event loop cannot
#: garbage-collect them mid-flight (RUF006). Entries are removed on completion.
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def _escape_label_value(value: str) -> str:
    """Escape a label value per the Prometheus text exposition spec."""
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _prometheus_labels(labels: dict[str, str]) -> str:
    """Render labels as a valid comma-separated ``k="v"`` Prometheus fragment."""
    return ",".join(f'{k}="{_escape_label_value(v)}"' for k, v in sorted(labels.items()))


def _spawn_best_effort(coro: Coroutine[Any, Any, Any]) -> None:
    """Schedule a coroutine with a strong reference; no-op without a running loop.

    The Redis aggregation is best-effort and must never break request handling.
    When there is no running event loop (e.g. a sync/threadpool caller) the
    coroutine is closed without scheduling instead of silently dropping metrics
    via the old ``except RuntimeError: pass`` branch.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        close = getattr(coro, "close", None)
        if callable(close):
            close()
        return
    task = loop.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


class _Metrics:
    """Thread-safe in-process metrics collector."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._request_count: dict[str, int] = defaultdict(int)
        self._request_duration_sum: dict[str, float] = defaultdict(float)
        self._task_executions: dict[str, int] = defaultdict(int)
        self._start_time = time.time()

    def record_request(self, method: str, path: str, status: int, duration_s: float) -> None:
        key = f"{method}{_KEY_SEP}{path}{_KEY_SEP}{status}"
        with self._lock:
            self._request_count[key] += 1
            self._request_duration_sum[key] += duration_s

    def record_task_execution(self, status: str) -> None:
        with self._lock:
            self._task_executions[status] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "request_count": dict(self._request_count),
                "request_duration_sum": dict(self._request_duration_sum),
                "task_executions": dict(self._task_executions),
                "uptime_seconds": time.time() - self._start_time,
            }

    def to_prometheus(self) -> str:
        """Render metrics in Prometheus text exposition format."""
        lines: list[str] = []
        snap = self.snapshot()

        lines.append("# HELP akshare_uptime_seconds Time since process start")
        lines.append("# TYPE akshare_uptime_seconds gauge")
        lines.append(f"akshare_uptime_seconds {snap['uptime_seconds']:.1f}")

        lines.append("# HELP akshare_http_requests_total Total HTTP requests")
        lines.append("# TYPE akshare_http_requests_total counter")
        for key, count in snap["request_count"].items():
            method, path, status = key.split(_KEY_SEP, 2)
            norm_path = _normalize_path(path)
            labels = _prometheus_labels(
                {"method": method, "path": norm_path, "status": status}
            )
            lines.append(f"akshare_http_requests_total{{{labels}}} {count}")

        lines.append(
            "# HELP akshare_http_request_duration_seconds_total Sum of HTTP request durations"
        )
        lines.append("# TYPE akshare_http_request_duration_seconds_total counter")
        for key, total in snap["request_duration_sum"].items():
            method, path, status = key.split(_KEY_SEP, 2)
            norm_path = _normalize_path(path)
            labels = _prometheus_labels(
                {"method": method, "path": norm_path, "status": status}
            )
            lines.append(
                f"akshare_http_request_duration_seconds_total{{{labels}}} {total:.4f}"
            )

        lines.append("# HELP akshare_task_executions_total Total task executions by status")
        lines.append("# TYPE akshare_task_executions_total counter")
        for status, count in snap["task_executions"].items():
            lines.append(
                f"akshare_task_executions_total{{{_prometheus_labels({'status': str(status)})}}} {count}"
            )

        lines.append("")
        return "\n".join(lines)


def _normalize_path(path: str) -> str:
    """Reduce path cardinality by replacing dynamic segments."""
    parts = path.strip("/").split("/")
    normalized = []
    for part in parts:
        if part.isdigit():
            normalized.append(":id")
        else:
            normalized.append(part)
    return "/" + "/".join(normalized)


class _RedisMetricsAggregator:
    """Multi-process metrics aggregator using Redis."""

    def __init__(self, redis_client: Any | None):
        self._redis = redis_client
        self._prefix = "akshare:metrics"
        self._ttl = 300
        # Lazily-created, cached client. The old implementation built a new
        # client on every call and never closed it, leaking pools/sockets.
        self._cached_client: Any | None = None
        self._client_lock = threading.Lock()

    def _get_redis(self) -> Any:
        if self._redis:
            return self._redis
        if self._cached_client is not None:
            return self._cached_client
        try:
            import redis.asyncio as redis

            redis_url = os.getenv("REDIS_URL")
            if not redis_url:
                return None
            with self._client_lock:
                if self._cached_client is None:
                    self._cached_client = redis.from_url(redis_url)
            return self._cached_client
        except ImportError:
            logger.debug("Redis not available, metrics will not be aggregated")
            return None

    @staticmethod
    def _encode_key(name: str, labels: dict[str, str]) -> str:
        # Unit-separator-joined so label values (including paths containing ":")
        # round-trip unambiguously.
        label_part = _KEY_SEP.join(f"{k}={v}" for k, v in sorted(labels.items()))
        return f"{name}{_KEY_SEP}{label_part}"

    @staticmethod
    def _decode_key(suffix: str) -> tuple[str, dict[str, str]]:
        name, _, label_part = suffix.partition(_KEY_SEP)
        labels: dict[str, str] = {}
        if label_part:
            for pair in label_part.split(_KEY_SEP):
                k, _, v = pair.partition("=")
                labels[k] = v
        return name, labels

    async def increment_counter(self, name: str, labels: dict[str, str], value: float = 1.0) -> None:
        r = self._get_redis()
        if not r:
            return
        try:
            key = f"{self._prefix}{_KEY_SEP}{self._encode_key(name, labels)}"
            await r.incrbyfloat(key, value)
            await r.expire(key, self._ttl)
        except Exception as e:
            logger.debug(f"Failed to increment Redis metric: {e}")

    async def get_aggregated_metrics(self) -> dict[str, list[dict[str, Any]]]:
        r = self._get_redis()
        if not r:
            return {}
        try:
            result: dict[str, list[dict[str, Any]]] = {}
            cursor = 0
            while True:
                cursor, keys = await r.scan(
                    cursor=cursor, match=f"{self._prefix}{_KEY_SEP}*", count=100
                )
                if not keys:
                    break
                for key in keys:
                    value = await r.get(key)
                    if not value:
                        continue
                    raw = key.decode() if isinstance(key, bytes) else key
                    suffix = raw[len(self._prefix) + 1 :] if raw.startswith(self._prefix + _KEY_SEP) else raw
                    name, labels = self._decode_key(suffix)
                    result.setdefault(name, []).append(
                        {"labels": labels, "value": float(value)}
                    )
                if cursor == 0:
                    break
            return result
        except Exception as e:
            logger.debug(f"Failed to get aggregated metrics: {e}")
            return {}


redis_aggregator: _RedisMetricsAggregator | None = None


def init_redis_aggregator() -> None:
    global redis_aggregator
    redis_aggregator = _RedisMetricsAggregator(None)


def record_request_with_aggregation(
    method: str, path: str, status: int, duration_s: float
) -> None:
    metrics.record_request(method, path, status, duration_s)
    if redis_aggregator:
        labels = {
            "method": method,
            "path": _normalize_path(path),
            "status": str(status),
        }
        # Strong references via _spawn_best_effort prevent GC of these tasks and
        # the no-running-loop case is handled explicitly instead of a bare pass.
        _spawn_best_effort(redis_aggregator.increment_counter("http_requests_total", labels))
        _spawn_best_effort(
            redis_aggregator.increment_counter(
                "http_request_duration_seconds_total", labels, duration_s
            )
        )


metrics = _Metrics()


@router.get("/metrics")
async def prometheus_metrics() -> Response:
    """Prometheus-compatible metrics endpoint."""
    local_metrics = metrics.to_prometheus()

    if redis_aggregator:
        try:
            aggregated = await redis_aggregator.get_aggregated_metrics()
            if aggregated:
                lines = [local_metrics]
                lines.append("\n# Multi-process aggregated metrics from Redis")
                lines.append("# HELP akshare_multiprocess_http_requests_total Aggregated HTTP requests across all workers")
                lines.append("# TYPE akshare_multiprocess_http_requests_total counter")
                for entry in aggregated.get("http_requests_total", []):
                    label_fragment = _prometheus_labels(entry["labels"])
                    lines.append(
                        f"akshare_multiprocess_http_requests_total{{{label_fragment}}} {int(entry['value'])}"
                    )
                lines.append(
                    "# HELP akshare_multiprocess_http_request_duration_seconds_total Aggregated request durations"
                )
                lines.append("# TYPE akshare_multiprocess_http_request_duration_seconds_total counter")
                for entry in aggregated.get("http_request_duration_seconds_total", []):
                    label_fragment = _prometheus_labels(entry["labels"])
                    lines.append(
                        f"akshare_multiprocess_http_request_duration_seconds_total{{{label_fragment}}} {entry['value']:.4f}"
                    )
                local_metrics = "\n".join(lines)
        except Exception as e:
            logger.debug(f"Failed to get aggregated metrics: {e}")

    return Response(
        content=local_metrics,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
