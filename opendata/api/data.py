"""Data acquisition API routes.

Provides endpoints for manual data download and progress tracking.
"""

import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opendata.api.dependencies import CurrentUser, get_db
from opendata.api.schemas import (
    APIResponse,
    DataDownloadRequest,
    DataDownloadResponse,
    DownloadProgressResponse,
    SourceCatalog,
)
from opendata.data.capability import Capability
from opendata.data.registry import authority_baseline, get_registry
from opendata.models.interface import DataInterface
from opendata.models.task import TaskExecution, TaskStatus, TriggeredBy
from opendata.models.user import UserRole
from opendata.services.data_acquisition import DataAcquisitionService
from opendata.utils.constants import ESTIMATED_DOWNLOAD_SECONDS

router = APIRouter()


def _assert_can_access_execution(execution: TaskExecution, current_user: CurrentUser) -> None:
    """Authorize access to a manual download execution (P0-06).

    Owner or admin only. Scheduler-owned rows (no operator) are not reachable
    through the manual download endpoints. Returns 404 semantics are handled by
    the caller; a forbidden cross-user read raises 403.
    """
    if current_user.role is UserRole.ADMIN:
        return
    if execution.operator_id is None or execution.operator_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this execution",
        )


# Service instance
data_service = DataAcquisitionService()

#: In-flight manual downloads, keyed by execution id.
#: The event loop keeps only a *weak* reference to a scheduled task, so a
#: fire-and-forget ``create_task`` whose only reference is a function-local can
#: be garbage-collected before it runs. This registry is that strong reference
#: (the same idiom as ``opendata.api.pipeline._TASKS``), and it also lets a
#: caller await the task the route scheduled.
_DOWNLOAD_TASKS: dict[int, asyncio.Task[None]] = {}


@router.get("/capabilities")
async def list_capabilities(current_user: CurrentUser) -> list[Capability]:
    """List registered provider capabilities (design §4.3, FR-2).

    Every registered data-source capability with its routing fields
    and verification state; unverified capabilities do not serve
    ``source="auto"`` requests (FR-3).
    """
    return get_registry().capabilities()


@router.get("/sources")
async def list_sources(current_user: CurrentUser) -> SourceCatalog:
    """List the authority baseline and the registered sources (design §4.4).

    ``authority`` is the domain -> ordered-sources table that drives
    ``source="auto"`` routing; ``registered`` inverts the live
    registry into a source -> domains view.
    """
    registered: dict[str, list[str]] = {}
    for capability in get_registry().capabilities():
        registered.setdefault(capability.source, []).append(capability.domain)
    return SourceCatalog(
        authority={domain: list(sources) for domain, sources in authority_baseline().items()},
        registered={source: sorted(domains) for source, domains in registered.items()},
    )


def _log_task_exception(task: asyncio.Task) -> None:
    """Log unhandled exceptions from background asyncio tasks."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        # loguru renders with str.format: the logging idiom ("%s", arg) drops
        # the arguments and leaves the template in the log.
        logger.error(
            "Unhandled exception in background task: {}: {}",
            type(exc).__name__,
            exc,
        )


@router.post("/download", status_code=status.HTTP_202_ACCEPTED)
async def trigger_download(
    request: DataDownloadRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DataDownloadResponse:
    """Trigger manual data download.

    Initiates data acquisition for the specified interface.
    Returns execution ID immediately for progress tracking.
    The actual download runs as a background task, kept referenced in
    :data:`_DOWNLOAD_TASKS` until it completes.
    """
    # Get interface
    result = await db.execute(select(DataInterface).where(DataInterface.id == request.interface_id))
    iface = result.scalar_one_or_none()

    if iface is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data interface not found",
        )

    if not iface.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Data interface is not active",
        )

    # Create task execution record
    execution = TaskExecution(
        execution_id=f"dl_{uuid.uuid4().hex[:12]}",
        task_id=None,  # Manual download has no parent task
        script_id=iface.name,
        status=TaskStatus.PENDING,
        retry_count=0,
        # Attribute the manual download so ownership-based authorization is
        # possible on the status/result endpoints (P0-06).
        triggered_by=TriggeredBy.MANUAL,
        operator_id=current_user.id,
    )

    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    # Capture IDs before launching background task (request db session
    # will be closed after the response is sent)
    exec_id = execution.id
    iface_id = iface.id
    params = request.parameters

    # Launch download in the background with its own sessions: main db
    # for metadata/execution state, data warehouse for the data table
    # (FR-17 session routing fix).
    async def _bg_download() -> None:
        from opendata.core.database import async_session_maker as _sm
        from opendata.core.database import data_session_maker as _dsm

        async with _sm() as bg_db, _dsm() as bg_data_db:
            try:
                await data_service.execute_download(
                    execution_id=exec_id,
                    interface_id=iface_id,
                    parameters=params,
                    db=bg_db,
                    data_db=bg_data_db,
                )
            except Exception as e:
                logger.error(
                    "Background download failed for execution {}: {}",
                    exec_id,
                    e,
                )

    bg = asyncio.create_task(_bg_download())
    # Hold the task until it finishes: the loop's own reference is weak, and a
    # download dropped by the collector is a 202 that never does any work.
    _DOWNLOAD_TASKS[exec_id] = bg

    def _forget(task: asyncio.Task, *, execution_id: int = exec_id) -> None:
        # Release the reference the moment the task is done, so the registry
        # stays bounded by the number of downloads actually in flight.
        _DOWNLOAD_TASKS.pop(execution_id, None)
        _log_task_exception(task)

    bg.add_done_callback(_forget)

    return DataDownloadResponse(
        execution_id=execution.id,
        status="pending",
        message="Data download started",
    )


@router.post("/download/{execution_id}/cancel")
async def cancel_download(
    execution_id: int,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Cancel an in-flight manual download.

    Performs a real cooperative cancellation: the tracked asyncio task is
    cancelled and awaited, and the execution is persisted as CANCELLED by the
    acquisition layer instead of completing as a phantom success (AC4-32).
    """
    result = await db.execute(
        select(TaskExecution).where(TaskExecution.id == execution_id)
    )
    execution = result.scalar_one_or_none()
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Execution not found",
        )
    _assert_can_access_execution(execution, current_user)

    task = _DOWNLOAD_TASKS.get(execution_id)
    if task is None or task.done():
        return APIResponse(
            success=True,
            message="No active download task to cancel",
            data={"execution_id": execution_id, "status": execution.status.value},
        )

    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        # execute_download persists CANCELLED before re-raising.
        pass

    return APIResponse(
        success=True,
        message="Download cancelled",
        data={"execution_id": execution_id, "status": TaskStatus.CANCELLED.value},
    )



@router.get(
    "/download/{execution_id}/status",
)
async def get_download_progress(
    execution_id: int,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DownloadProgressResponse:
    """Get download progress.

    Returns current status and progress of data download.
    """
    result = await db.execute(select(TaskExecution).where(TaskExecution.id == execution_id))
    execution = result.scalar_one_or_none()

    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Execution not found",
        )

    _assert_can_access_execution(execution, current_user)

    # Calculate progress
    progress = 0.0
    if execution.status == TaskStatus.COMPLETED:
        progress = 100.0
    elif execution.status == TaskStatus.RUNNING:
        if execution.start_time:
            now = datetime.now(timezone.utc)
            st = execution.start_time
            # Handle naive vs aware datetime comparison
            if st.tzinfo is None:
                st = st.replace(tzinfo=timezone.utc)
            elapsed = (now - st).total_seconds()
            # Simple progress estimate (could be improved with actual progress tracking)
            progress = min(50.0, elapsed * 2)
    elif execution.status == TaskStatus.FAILED:
        progress = 0.0

    # Estimate completion (rough estimate for running tasks)
    estimated_completion = None
    if execution.status == TaskStatus.RUNNING and execution.start_time:
        estimated_completion = execution.start_time.timestamp() + ESTIMATED_DOWNLOAD_SECONDS

    return DownloadProgressResponse(
        execution_id=execution.id,
        status=execution.status.value,
        progress=progress,
        message=execution.error_message if execution.status == TaskStatus.FAILED else None,
        rows_processed=execution.rows_after,
        started_at=execution.start_time,
        estimated_completion=datetime.fromtimestamp(estimated_completion, timezone.utc)
        if estimated_completion
        else None,
    )


@router.get("/download/{execution_id}/result")
async def get_download_result(
    execution_id: int,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Get download result data.

    Returns the actual data from completed download.
    For successful downloads, returns the data rows.
    """
    result = await db.execute(select(TaskExecution).where(TaskExecution.id == execution_id))
    execution = result.scalar_one_or_none()

    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Execution not found",
        )

    _assert_can_access_execution(execution, current_user)

    if execution.status == TaskStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_202_ACCEPTED,
            detail="Download still in progress",
        )

    if execution.status == TaskStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_202_ACCEPTED,
            detail="Download queued",
        )

    if execution.status == TaskStatus.FAILED or execution.status == TaskStatus.TIMEOUT:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Download failed: {execution.error_message}",
        )

    # Return success info
    return APIResponse(
        success=True,
        message="Download completed",
        data={
            "execution_id": execution_id,
            "rows_affected": execution.rows_after,
            "duration_ms": execution.duration,
            "completed_at": execution.end_time.isoformat() if execution.end_time else None,
        },
    )
