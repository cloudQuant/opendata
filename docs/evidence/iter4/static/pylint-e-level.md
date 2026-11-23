# pylint cross-check (AC4-26)

Tool: pylint 3.3.5 / astroid 3.3.8. Command (errors only, matching the
iter3 evidence):

`pylint --disable=all --enable=E <high-risk files>`

Files: api/auth.py, api/data.py, api/settings.py, api/tables.py,
core/config.py, core/database.py, services/script_service.py,
services/retry_service.py, api/websocket.py, api/published_access.py.

## Result: 0 real errors, rating 9.79/10
The only E-level findings are 6 `E1102 func.count is not callable` in
api/tables.py and services/script_service.py. These are known SQLAlchemy
false positives: `sqlalchemy.func.count(...)` is a dynamic SQL construct,
not a Python callable, and executes correctly at runtime.

The same 6 E1102 findings are present on the baseline (166f0eead) when run
identically against checked-out files, and the iter4 diff does not touch any
of the flagged lines. They are recorded, not "fixed", because suppressing or
reworking them would add noise without changing behavior.

W0613 (unused-argument) findings from the broader pylint view were addressed
where they indicated real defects: e.g. the previously-unused
`current_user` on download endpoints now drives owner authorization
(P0-06), and config's validator uses the `info` argument (P0-01).
Framework-injected dependencies that must keep their signature remain.
