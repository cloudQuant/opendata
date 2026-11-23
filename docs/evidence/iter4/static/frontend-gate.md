# Frontend gate evidence (AC4-22)

The frontend lint/typecheck/test targets are already members of `make gate`
(Makefile gate target invokes `frontend-lint`, `frontend-typecheck`,
`frontend-collection`, `frontend-test`, `frontend-e2e`). This records a clean
local run of the three non-browser gates on the iter4 branch.

Environment: node v24.17.0, npm, deps installed in `frontend/node_modules`.

| Check | Command | Result |
|---|---|---|
| Lint (check-only, no rewrite) | `cd frontend && npx eslint .` | exit 0 — 0 errors, 36 pre-existing warnings (no-explicit-any / no-floating-promises), non-blocking |
| Type check | `cd frontend && npx vue-tsc -b --force` | exit 0 — no type errors |
| Unit tests | `cd frontend && npx vitest run --testTimeout=15000` | exit 0 — 41 files, 290 tests passed |

The 36 lint warnings are the recorded baseline (existing `any`/floating-promise
usage); the iter4 backend work did not touch frontend sources, so no new
violations were introduced. Browser e2e (`frontend-e2e`) requires the Playwright
browser stack and is run in CI rather than this offline environment.
