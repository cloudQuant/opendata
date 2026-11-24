# RUF012 review (AC4-14)

Rule `RUF012` (mutable class attributes -> ClassVar) is **not in the project's
enabled ruff rule set**; it is run as an advisory check. The iter4 branch
resolved every first-party case that is safe to annotate and recorded a
written rationale for the remainder, so the advisory count only contains
framework/ported-code exclusions.

## Annotated with ClassVar (behavior-preserving)
- `opendata/afi_port/services/interface_loader.py` — `CATEGORY_MAPPING: ClassVar`
- `opendata/pipeline/sina_lrb_raw_capture.py` — `_MESSAGES: ClassVar`
- `opendata/data/providers/fred/models/treasury_rates.py` — `series_by_maturity: ClassVar`
- `opendata/data/providers/intrinio/models/iter2_financials.py` — `tag_mapping: ClassVar` (5 sites)

## Documented exclusions (6 remaining advisory hits)
SQLAlchemy declarative `__table_args__` must stay a plain dict; wrapping it in
`ClassVar` changes how the declarative metaclass discovers table options and
risks breaking ORM mapping. Ported akshare scripts are kept byte-close to
upstream to preserve the diff/merge path and are out of the refactor scope.

| Location | Attribute | Reason |
|---|---|---|
| `opendata/core/database.py:49` | `Base.__table_args__`-style dict | SQLAlchemy declarative internals |
| `opendata/models/interface.py:40` | `__table_args__` | SQLAlchemy declarative internals |
| `opendata/models/data_script.py:55` | `__table_args__` | SQLAlchemy declarative internals |
| `data_fetch/.../fund_scale_open_sina.py:41` | `FUND_TYPES` | ported akshare script, upstream parity |
| `data_fetch/.../stock_hsgt_board_rank_em.py:38` | `SYMBOL_MAP` | ported akshare script, upstream parity |
| `data_fetch/.../stock_hsgt_board_rank_em.py:43` | `INDICATOR_MAP` | ported akshare script, upstream parity |

## Reproduction
`ruff check opendata --exclude '**/_vendor/**' --select RUF012`
returns exactly the 6 documented exclusions and zero first-party annotatable
cases. Enabling RUF012 in the gate would require per-line `noqa` on these six
with the rationales above; it is intentionally left advisory.
