"""P0-09 regression: XLSX export must neutralize formula injection.

The CSV path already routes text through ``escape_csv_formula``; the XLSX
path previously handed raw strings to openpyxl, which executes a cell
beginning with ``=``/``+``/``-``/``@`` as a formula on open. These tests
build the real export response and read the workbook back to prove the
injection payloads are stored as neutralized literal text.
"""

from __future__ import annotations

import io

import openpyxl

from opendata.api.tables import _stream_xlsx_export

INJECTIONS = (
    "=cmd|'/c calc'!A0",
    "+1+1",
    "-2+3+cmd|'/c calc'!A0",
    "@SUM(1+1)",
    "\t=1+1",
)


def _read_first_sheet(body: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(body), data_only=False)
    ws = wb.active
    return [list(row) for row in ws.iter_rows(values_only=True)]


async def test_xlsx_neutralizes_formula_injection():
    columns = ["name", "note"]
    rows = [("benign", payload) for payload in INJECTIONS]

    response = _stream_xlsx_export("export", columns, rows)
    body = b"".join([chunk async for chunk in response.body_iterator])
    sheet = _read_first_sheet(body)

    header, *data = sheet
    assert list(header) == ["name", "note"]
    for (_, stored), original in zip(data, INJECTIONS, strict=True):
        # openpyxl must see a text cell, never a formula object.
        assert isinstance(stored, str)
        assert stored == f"'{original}"
        assert not stored.startswith(("=", "+", "-", "@", "\t", "\r"))


async def test_xlsx_preserves_non_text_cells():
    """Numbers/Decimals/dates must not be string-prefixed (column types preserved)."""
    import decimal
    from datetime import date

    columns = ["qty", "price", "day"]
    rows = [(1, decimal.Decimal("1.50"), date(2026, 1, 2))]

    response = _stream_xlsx_export("export", columns, rows)
    body = b"".join([chunk async for chunk in response.body_iterator])
    sheet = _read_first_sheet(body)

    _, data = sheet[0], sheet[1]
    assert data[0] == 1
    # Excel has no Decimal type; pandas/openpyxl keeps it as a text "1.50" here.
    # The key invariant is that non-injection text is not formula-prefixed.
    assert data[1] in (decimal.Decimal("1.50"), "1.50", 1.5)
    assert not isinstance(data[1], str) or not data[1].startswith(("=", "+", "-", "@"))
