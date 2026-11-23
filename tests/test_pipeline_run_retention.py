"""Iter4 AC4-16: manual run retention evicts the oldest, not a random id."""

from __future__ import annotations

from opendata.api import pipeline as run_api


def test_remember_evicts_oldest_by_insertion_order():
    run_api._RUNS.clear()
    run_api._TASKS.clear()
    try:
        cap = run_api._RUNS_KEPT
        # The first inserted id sorts lexicographically last — exactly the
        # case the old sorted() eviction got wrong.
        first = "zzz"
        run_api._remember(first, {"run_id": first, "seq": 0})
        middle = [f"m{i:03d}" for i in range(cap - 1)]
        for i, rid in enumerate(middle, start=1):
            run_api._remember(rid, {"run_id": rid, "seq": i})
        assert len(run_api._RUNS) == cap

        # One more insertion evicts the OLDEST (first inserted "zzz"), even
        # though it sorts last lexicographically.
        run_api._remember("new01", {"run_id": "new01"})
        assert first not in run_api._RUNS
        assert "new01" in run_api._RUNS
        assert len(run_api._RUNS) == cap
    finally:
        run_api._RUNS.clear()
        run_api._TASKS.clear()


def test_remember_keeps_window_size():
    run_api._RUNS.clear()
    run_api._TASKS.clear()
    try:
        for i in range(run_api._RUNS_KEPT + 10):
            run_api._remember(f"r{i:04d}", {"run_id": f"r{i:04d}"})
        assert len(run_api._RUNS) == run_api._RUNS_KEPT
        # The most recent N are retained.
        assert "r0029" in run_api._RUNS
        assert "r0000" not in run_api._RUNS
    finally:
        run_api._RUNS.clear()
        run_api._TASKS.clear()
