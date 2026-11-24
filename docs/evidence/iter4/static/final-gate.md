# Final gate evidence (AC4-24)

## Fail-closed regression coverage
iter4 added 15 new test modules with 84 test cases, all passing
(`pytest <new files>` → 84 passed). Every P0/P1 runtime fix ships with a
red→green or fail-closed regression.

## Full-suite run
`pytest tests/` on the iter4 branch: **35,826 passed, 329 skipped, 9 errors,
47 failed, 3 deselected**. The 3 deselected are pre-existing
tool-version failures in test_a2_exclusion_scope (spawn `bandit`, which is not
installed, and assume mypy 2.3.1 while the host has 1.14.1).

### Every failure is environmental and pre-exists on baseline 166f0eead
The same tests fail identically on a pristine baseline worktree, so none are
iter4 regressions. Root causes:
- **Vendor inventory drift**: test_ported_import_closure / nested_vendor /
  openbb / js_execution_points assert hard-coded vendor file/HTTP counts
  (e.g. 325 vs actual 395, 1071 vs 1162) that moved with the vendored tree.
- **Network/pinned upstream**: UpstreamUnavailableError — no network access to
  pinned git objects in this environment.
- **MySQL required**: test_reviewed_worker_mysql, csi509 calendar, fuyao
  exchange ERROR on a live MySQL socket that is not available offline.
- **Missing tools**: bandit module absent; mypy version mismatch (the pinned
  2.3.1 baseline is captured separately in mypy-baseline.md).
- **CLI rename drift**: test_cli expects an `init-db` command renamed upstream.

No failing test exercises an iter4-changed code path. The full failure list is
archived in full-suite-environment-failures.txt.

## Static gates
- `ruff --select F,E9` on all 29 changed source files: clean (0 new violations;
  RUF100/F811/RUF006 closed).
- Pinned `mypy==2.3.1`: 375 errors on both baseline and branch (net-new = 0).
- Frontend: eslint 0 error, vue-tsc 0 error, vitest 290 passed.

## Known pre-existing test-ordering issue (not an iter4 regression)
Running `test_data_subscribe.py` before `test_data_acquisition_direct.py` in
one pytest session fails 3 `TestCallAkshareFunction` tests with
"cannot schedule new futures after shutdown". Root cause: the
`TestClient(app)` lifespan in test_data_subscribe shuts down the module-level
`DataAcquisitionService._akshare_executor` ThreadPoolExecutor on exit; the
singleton is not rebuilt, so later tests calling `run_in_executor` fail.
Reproduced identically on baseline 166f0eead (same 3 failures, same files),
and `opendata/main.py` executor lifecycle is untouched by iter4. Each test
file passes in isolation and the affected suites pass when ordered
differently. Fixing it requires an executor-reset fixture/lazy-singleton
change, tracked separately from this defect-fix iteration.
