"""Data table API routes.

Provides endpoints for managing data tables created by data acquisition.
"""

import asyncio
import csv
import io
import re
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from loguru import logger
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from opendata.api.dependencies import (
    CurrentAdmin,
    CurrentUser,
    get_db,
)
from opendata.api.schemas import (
    APIResponse,
    PaginatedParams,
    TableResponse,
    TableSchemaResponse,
)
from opendata.core.database import get_data_db
from opendata.models.data_table import DataTable
from opendata.pipeline.table_page import page_sql, table_shape
from opendata.utils.constants import CSV_EXPORT_BATCH_SIZE, XLSX_EXPORT_ROW_LIMIT
from opendata.utils.db_result import get_columns_from_result
from opendata.utils.helpers import safe_table_name
from opendata.utils.serialization import escape_csv_formula, serialize_for_csv, serialize_for_json

router = APIRouter()


def _stream_xlsx_export(
    safe_filename: str,
    columns: list[str],
    rows: list[tuple],
) -> StreamingResponse:
    """Build StreamingResponse for Excel export."""
    import pandas as pd

    # P0-09: openpyxl treats a cell beginning with =/+/-/@ (or tab/CR) as a
    # formula, so externally acquired strings like "=cmd|'/c calc'!A0" would
    # execute when the workbook is opened. Neutralize text cells with the same
    # OWASP apostrophe prefix the CSV path already uses; non-strings
    # (Decimal/dates/numbers) are left untouched to preserve column types.
    safe_rows = [
        tuple(escape_csv_formula(cell) if isinstance(cell, str) else cell for cell in row)
        for row in rows
    ]
    df = pd.DataFrame(safe_rows, columns=columns)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}.xlsx"'},
    )


async def _csv_export_stream(
    data_db: AsyncSession,
    safe_name: str,
    limit: int,
) -> AsyncIterator[str]:
    """Async generator for CSV export in batches."""
    offset = 0
    header_written = False
    while offset < limit:
        batch_limit = min(CSV_EXPORT_BATCH_SIZE, limit - offset)
        query = text(f"SELECT * FROM {safe_name} LIMIT :limit OFFSET :offset")  # nosec B608  # caller passes _get_safe_table_name
        data_result = await data_db.execute(query, {"limit": batch_limit, "offset": offset})
        columns = get_columns_from_result(data_result)
        rows = data_result.fetchall()

        if not rows:
            if not header_written and columns:
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(columns)
                yield buf.getvalue()
            break

        buf = io.StringIO()
        writer = csv.writer(buf)
        if not header_written:
            writer.writerow(columns)
            header_written = True
        for row in rows:
            writer.writerow([serialize_for_csv(v) for v in row])
        yield buf.getvalue()

        offset += len(rows)
        if len(rows) < batch_limit:
            break


def _get_safe_table_name(table_name: str) -> str:
    """Get safe table name for SQL, raising HTTP 400 on invalid input.

    Args:
        table_name: Raw table name from metadata

    Returns:
        Backtick-quoted safe table name

    Raises:
        HTTPException: 400 if table name is invalid (e.g. SQL injection attempt)
    """
    try:
        return safe_table_name(table_name)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid table name: {e!s}",
        ) from e


@router.get("/warehouse")
async def list_warehouse_tables(
    current_user: CurrentUser,
    layer: Literal["all", "ods", "dwd"] = Query("all", description="Layer filter"),
) -> APIResponse:
    """List the warehouse ods/dwd tables (B5.2: TablesView 分层适配).

    The physical data tables live in the data warehouse; this is the
    layer-aware view of them - name, layer, the domain/source the name
    encodes, row count and an approximate size. Read-only: it exists so
    the frontend can show what the data layer actually holds, separate
    from the legacy ``data_tables`` registry.

    Args:
        current_user: Authenticated user.
        layer: ``all`` / ``ods`` / ``dwd``.
        data_db: Data-warehouse session.

    Returns:
        The warehouse tables, sorted by name.
    """
    try:
        rows = await asyncio.to_thread(_query_warehouse_tables)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list warehouse tables: {exc!s}",
        ) from exc
    tables = []
    for row in rows:
        name, row_count, size_mb = row
        table_layer = "ods" if name.startswith("ods_") else "dwd"
        if layer != "all" and table_layer != layer:
            continue
        tables.append(
            {
                "table": name,
                "layer": table_layer,
                "domain": _domain_of(name, table_layer),
                "source": _source_of(name) if table_layer == "ods" else None,
                "rows": row_count,
                "size_mb": size_mb,
            }
        )
    return APIResponse(
        success=True, message="success", data={"count": len(tables), "tables": tables}
    )


def _query_warehouse_tables() -> list[tuple[str, int, float]]:
    """Read the ods/dwd table inventory from the data warehouse.

    Uses the process-wide sync engine (NullPool, no cross-loop pool
    reuse) the same way the data-query endpoints do.

    Returns:
        ``(table_name, table_rows, size_mb)`` rows.
    """
    from opendata.api.data_query import get_warehouse_engine

    with get_warehouse_engine().connect() as connection:
        result = connection.execute(
            text(
                "SELECT TABLE_NAME, TABLE_ROWS, "
                "ROUND(DATA_LENGTH / 1024 / 1024, 1) AS size_mb "
                "FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND (TABLE_NAME LIKE 'ods\\_%' OR TABLE_NAME LIKE 'dwd\\_%') "
                "ORDER BY TABLE_NAME"
            )
        )
        return [(str(row[0]), int(row[1] or 0), float(row[2] or 0.0)) for row in result.fetchall()]


def _domain_of(table: str, layer: str) -> str:
    """Derive the domain identifier from a warehouse table name.

    Args:
        table: Table name (``ods_<domain>_<source>`` / ``dwd_<domain>``).
        layer: Layer of the table.

    Returns:
        The domain identifier.
    """
    parts = table.split("_", 2)
    if layer == "dwd" and len(parts) >= 2:
        return parts[1]
    if layer == "ods" and len(parts) >= 3:
        return parts[1]
    return table


def _source_of(table: str) -> str:
    """Derive the source from an ods table name.

    Args:
        table: Table name (``ods_<domain>_<source>``).

    Returns:
        The source identifier (or the tail when the split is uneven).
    """
    return table.split("_", 2)[-1] if table.count("_") >= 2 else table


@router.get(
    "/",
)
async def list_tables(
    current_user: CurrentUser,
    search: str | None = Query(
        None, description="Search in table name, display name, or description"
    ),
    params: PaginatedParams = Depends(),
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """List data tables.

    Returns paginated list of data tables with metadata.
    """
    # Build query
    query = select(DataTable)

    if search:
        search_pattern = f"%{search}%"
        query = query.where(
            (DataTable.table_name.ilike(search_pattern))
            | (DataTable.table_comment.ilike(search_pattern))
        )

    # Get total count
    count_query = select(func.count()).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Get paginated results
    query = (
        query.order_by(DataTable.updated_at.desc())
        .offset((params.page - 1) * params.page_size)
        .limit(params.page_size)
    )

    result = await db.execute(query)
    tables = result.scalars().all()

    items = [TableResponse.model_validate(table) for table in tables]

    return APIResponse(
        success=True,
        message="success",
        data={
            "items": [item.model_dump(mode="json") for item in items],
            "total": total,
            "page": params.page,
            "page_size": params.page_size,
            "total_pages": (total + params.page_size - 1) // params.page_size,
        },
    )


@router.get(
    "/{table_id}",
)
async def get_table(
    table_id: int,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Get data table details.

    Returns detailed information about a specific data table.
    """
    result = await db.execute(select(DataTable).where(DataTable.id == table_id))
    table = result.scalar_one_or_none()

    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data table not found",
        )

    return APIResponse(
        success=True,
        message="success",
        data=TableResponse.model_validate(table).model_dump(mode="json"),
    )


@router.get(
    "/{table_id}/schema",
)
async def get_table_schema(
    table_id: int,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    data_db: AsyncSession = Depends(get_data_db),
) -> TableSchemaResponse:
    """Get data table schema.

    Returns the database schema for a specific table including
    column names, types, and constraints.
    """
    result = await db.execute(select(DataTable).where(DataTable.id == table_id))
    table = result.scalar_one_or_none()

    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data table not found",
        )

    # Get actual schema from data warehouse
    safe_name = _get_safe_table_name(table.table_name)
    try:
        query = text(f"DESCRIBE {safe_name}")
        schema_result = await data_db.execute(query)
        columns = [
            {
                "name": row[0],
                "type": row[1],
                "nullable": row[2] == "YES",
                "key": row[3] if row[3] else None,
                "default": row[4],
            }
            for row in schema_result.fetchall()
        ]
    except SQLAlchemyError:
        # If table doesn't exist or query fails, return empty
        columns = []

    return TableSchemaResponse(
        table_name=table.table_name,
        columns=columns,
        row_count=table.row_count,
        last_update_time=table.last_update_time,
    )


@router.get("/{table_id}/data")
async def get_table_data(
    table_id: int,
    current_user: CurrentUser,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    data_db: AsyncSession = Depends(get_data_db),
) -> APIResponse:
    """Get data from table.

    Returns actual data rows from the specified table.
    """
    result = await db.execute(select(DataTable).where(DataTable.id == table_id))
    table = result.scalar_one_or_none()

    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data table not found",
        )

    offset = (page - 1) * page_size
    limit = page_size

    # Query actual data from data warehouse. ods/dwd tables have no
    # surrogate id, so the order comes from the table shape (A4.3);
    # page_sql validates and quotes the identifier itself.
    try:
        columns, key_columns = await data_db.run_sync(
            lambda session: table_shape(session.connection(), table.table_name)
        )
        query = text(page_sql(table.table_name, columns=columns, key_columns=key_columns))
        data_result = await data_db.execute(query, {"limit": limit, "offset": offset})

        # Get column names from cursor description
        columns = get_columns_from_result(data_result)
        rows = data_result.fetchall()

        serialized_rows = [
            {col: serialize_for_json(row[i]) for i, col in enumerate(columns)} for row in rows
        ]

        return APIResponse(
            success=True,
            message="success",
            data={
                "table_name": table.table_name,
                "columns": columns,
                "rows": serialized_rows,
                "row_count": len(rows),
                "offset": offset,
                "limit": limit,
            },
        )
    except SQLAlchemyError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to query table data: {e!s}",
        ) from e


@router.delete(
    "/{table_id}",
)
async def delete_table(
    table_id: int,
    current_user: CurrentAdmin,
    db: AsyncSession = Depends(get_db),
    data_db: AsyncSession = Depends(get_data_db),
) -> APIResponse:
    """Delete data table.

    Admin only endpoint for dropping tables and metadata.
    """
    result = await db.execute(select(DataTable).where(DataTable.id == table_id))
    table = result.scalar_one_or_none()

    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data table not found",
        )

    # Drop the actual table from data warehouse
    safe_name = _get_safe_table_name(table.table_name)
    try:
        query = text(f"DROP TABLE IF EXISTS {safe_name}")
        await data_db.execute(query)
        await data_db.commit()
    except SQLAlchemyError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to drop table: {e!s}",
        ) from e

    # Delete metadata
    await db.delete(table)
    await db.commit()

    return APIResponse(
        success=True,
        message=f"Table {table.table_name} deleted successfully",
    )


@router.get("/{table_id}/export")
async def export_table_data(
    table_id: int,
    current_user: CurrentUser,
    format: str = Query("csv", pattern="^(csv|xlsx)$", description="Export format: csv or xlsx"),
    limit: int = Query(100000, ge=1, le=1000000, description="Maximum rows to export"),
    db: AsyncSession = Depends(get_db),
    data_db: AsyncSession = Depends(get_data_db),
) -> StreamingResponse:
    """Export table data as CSV or Excel file.

    CSV uses streaming to keep memory bounded for large tables.
    Excel is limited to 50,000 rows due to in-memory requirement.
    """
    result = await db.execute(select(DataTable).where(DataTable.id == table_id))
    table = result.scalar_one_or_none()

    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data table not found",
        )

    safe_name = _get_safe_table_name(table.table_name)
    safe_filename = re.sub(r"[^\w]", "_", table.table_name)
    xlsx_limit = min(limit, XLSX_EXPORT_ROW_LIMIT)

    if format == "xlsx":
        try:
            query = text(f"SELECT * FROM {safe_name} LIMIT :limit")  # nosec B608  # table from _get_safe_table_name
            data_result = await data_db.execute(query, {"limit": xlsx_limit})
            columns = get_columns_from_result(data_result)
            rows = data_result.fetchall()
        except SQLAlchemyError as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to query table data: {e!s}",
            ) from e
        return _stream_xlsx_export(safe_filename, columns, [tuple(row) for row in rows])

    return StreamingResponse(
        _csv_export_stream(data_db, safe_name, limit),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}.csv"'},
    )


async def _refresh_row_count(table: DataTable, data_db: AsyncSession) -> bool:
    """Refresh one table's row count; False when it is absent.

    Args:
        table: Registry row to update.
        data_db: Data-warehouse session.

    Returns:
        True when the count was refreshed.
    """
    safe_name = _get_safe_table_name(table.table_name)
    count_query = text(f"SELECT COUNT(*) FROM {safe_name}")  # nosec B608  # table from _get_safe_table_name
    try:
        count_result = await data_db.execute(count_query)
    except SQLAlchemyError as error:
        logger.debug("Table {} not in warehouse, skipping: {}", table.table_name, error)
        return False
    table.row_count = count_result.scalar() or 0
    return True


@router.post(
    "/refresh",
)
async def refresh_table_metadata(
    current_user: CurrentAdmin,
    db: AsyncSession = Depends(get_db),
    data_db: AsyncSession = Depends(get_data_db),
) -> APIResponse:
    """Refresh table metadata.

    Admin only endpoint to update row counts and schema info
    from actual database tables.
    """
    # Get all tables
    result = await db.execute(select(DataTable))
    tables = result.scalars().all()

    updated_count = 0

    for table in tables:
        if await _refresh_row_count(table, data_db):
            updated_count += 1

    await db.commit()

    return APIResponse(
        success=True,
        message=f"Refreshed metadata for {updated_count} tables",
    )
