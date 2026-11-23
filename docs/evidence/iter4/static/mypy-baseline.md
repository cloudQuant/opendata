# Pinned-mypy type baseline (AC4-19 / AC4-21)

## Tooling
- CI-pinned `mypy==2.3.1` (pyproject dev dependency) run in an isolated
  venv to avoid the local 1.14.1 differences; `python_version = 3.10`,
  config from `[tool.mypy]` in pyproject.toml.
- Scope: `mypy opendata alembic alembic_data` (the Makefile `typecheck`
  target). data_fetch is intentionally mypy-dark via explicit
  `[[tool.mypy.overrides]] ignore_errors/follow_imports=skip` and the
  exclude list — this is the documented AC4-21 ratchet, not a gap.

## Baseline comparison (pinned 2.3.1)
| Snapshot | Total errors | Files |
|---|---|---|
| baseline `166f0eead` | 375 | 209 |
| iter4 branch (after fixing the one newly-introduced error) | 375 | 209 |

Net new mypy errors introduced by iter4: **0**. The single new error
(`api/websocket.py` arg-type on the per-user routing change) was fixed by
narrowing `sub` to `str | int` before `int(...)`; WS tests stay green.

## Error taxonomy (full list: mypy-2.3.1-errors.txt)
Dominant category is `no-any-return` from SQLAlchemy/typed-dict dynamic
constructs — pre-existing A1 debt managed by the ratchet
(docs/quality/ratchet.json), not iter4 regressions. Two
`unused-ignore` in api/auth.py predate iter4 and are unchanged.

## AC4-21 (data_fetch typing)
data_fetch remains excluded by design (mypy-dark). Newly touched files in
that tree still pass the A2 ruff/bandit gates on touch; no mypy override
was weakened. Lifting the dark zone is a separate, larger ratchet effort
and is intentionally out of scope for this defect-fix iteration.
