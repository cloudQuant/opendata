# Exception-swallowing ratchet (AC4-25)

Measured with an AST scan (an `except` handler whose sole statement is
`pass`), excluding `opendata/data_fetch/**/_vendor/**`.

## Repo baseline
13 `except: pass` sites remain repo-wide. Each is either an intentional
idempotent control flow (`FileExistsError` on directory creation), an
expected lifecycle event (`WebSocketDisconnect`), cooperative cancellation
propagation, or best-effort cleanup whose failure must not mask the primary
error. None silently swallows a recoverable business/data error.

## iter4 changes (no new silent swallows)
- `services/data_acquisition.py` — rollback failure during cancellation now
  logs at debug instead of bare `pass`; the CancelledError still propagates.
- `api/websocket.py` — `WebSocketDisconnect` now logs (normal close), no
  longer a bare `pass`.
- `api/settings.py` — temp-file cleanup `OSError` logs at debug while the
  original exception is re-raised.
- `pipeline/raw_evidence.py` — both `FileExistsError` handlers keep `pass`
  (idempotent mkdir) but now carry explicit comments explaining intent.
- `api/data.py` — `except CancelledError: pass` in the cancel endpoint is the
  awaited cooperative cancellation, documented inline.

## Ratchet rule
New code must not introduce an undocumented bare `except: pass`; recoverable
errors on security/data paths are logged-and-reraised or mapped explicitly.
The iter4 branch added zero new uncommented swallow sites; touched-file sites
are either commented idempotent paths or now log.
