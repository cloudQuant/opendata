# data_fetch security hardening (AC4-17)

Advisory `ruff --select S101,S110,S301,S310,S311,S607` findings in
`opendata/data_fetch` were reviewed and the actionable ones fixed without
changing behavior. Note the project's per-file ignores mean several S codes
are non-enabled here, so fixes are real code hardening rather than noqa
suppressions (no new RUF100).

| Rule | Site | Resolution |
|---|---|---|
| S101 | core/database.py | Replaced the mypy-narrowing `assert` (removed under `python -O`) with an explicit runtime ValueError guard |
| S110 | utils/logger.py, scripts/.../index_zh_a_hist.py | Bare `except: pass` now logs (debug/warning) instead of swallowing |
| S310 | providers/binance_vision.py | Added an http/https scheme allowlist that rejects file:/custom schemes before urlopen |
| S311 | scripts/common/_endata_yien.py | Confirmed `random.random()` is only a non-cryptographic cache-buster; documented inline |
| S301 | scripts/.../fund_detail_info.py | `lost_codes.pkl` is a local cache written and read only by the same script (trusted, not user input); documented |
| S607 | utils/akshare_network_proxy.py | `lsof` now resolved via `shutil.which` to an absolute path; returns [] when absent, preventing PATH-shadowed execution |

Project-config ruff shows zero new violations on every edited file (and a
net decrease on three); all modules import and the data_subscribe suite passes.
