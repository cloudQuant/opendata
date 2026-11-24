# S608 SQL-construction review (AC4-18)

Command: `ruff check opendata scripts --exclude '**/_vendor/**' --select S608`

## Scope
66 advisory S608 findings across the first-party tree (52 in the count of
distinct file/line sites after ruff's grouping); 118 `# nosec B608`
annotations already document the reviewed sites. The project's
`per-file-ignores` carries the persistent S608 baseline for the known
parameterized-query modules (data_acquisition, ods_writer, query, table_page...).

## Why these are not injection vulnerabilities
Every flagged construction follows one safe pattern:
1. **Values are bind parameters.** DML passes values through SQLAlchemy
   `text(sql)` with a params dict/list (`:name` placeholders) or the DBAPI
   `cursor.execute(operation, params)`; user-supplied values are never
   concatenated into the statement string.
2. **Dynamic parts are identifiers, not values.** Table/column names go
   through `safe_table_name`/`safe_column_name` (regex `^[A-Za-z_][A-Za-z0-9_]*$`,
   backtick quoting) or are module constants (e.g. `WATERMARK_TABLE`).
3. **Pagination/filter identifiers** are validated before being interpolated.

Verified samples:
- `data_fetch/core/mysql_base.py` (9): f-string builds the statement shape;
  `safe_table` + `placeholders`; execution always carries `params`.
- `pipeline/watermark.py` (3): `WATERMARK_TABLE` literal + `:binds`, nosec
  rationale inline; `connection.execute(text(sql), params)`.
- `services/data_acquisition.py`: `execute(text(insert_sql), batch)` — the
  iter4 row-hash work kept full parameterization.

## iter4 impact
The iter4 changes that touch SQL (data_acquisition row_hash, watermark tail
replay, ods writer, settings env write) introduced **zero** new S608 sites
and did not weaken any existing identifier validation. No inline user-value
concatenation exists. The remaining findings are the tracked baseline; each
persistent nosec has a concrete reason rather than blanket suppression.
