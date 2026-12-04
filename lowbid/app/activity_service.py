import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal

logger = logging.getLogger("activity_service")

CURRENT_SESSION_ID = str(uuid.uuid4())
SERVER_START_TIME = datetime.now(timezone.utc)


async def log_activity(
    db: AsyncSession,
    event_type: str,
    summary: str,
    actor: str = "system",
    details: Optional[dict[str, Any]] = None,
) -> None:
    """Inserts an audit/activity record into activity_logs within the caller's session."""
    details_json = json.dumps(details, default=str) if details is not None else None
    await db.execute(
        text("""
            INSERT INTO activity_logs (log_id, event_type, actor, summary, details)
            VALUES (:log_id, :event_type, :actor, :summary, :details)
        """),
        {
            "log_id": str(uuid.uuid4()),
            "event_type": event_type,
            "actor": actor,
            "summary": summary,
            "details": details_json,
        },
    )


async def log_activity_standalone(
    event_type: str,
    summary: str,
    actor: str = "system",
    details: Optional[dict[str, Any]] = None,
) -> None:
    """Writes an activity log entry in its own transaction."""
    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                await log_activity(db, event_type, summary, actor=actor, details=details)
    except Exception as exc:
        logger.warning(f"Failed to record standalone activity log ({event_type}): {exc}")


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def record_server_startup() -> None:
    """Records server startup, closes any unclosed prior session, and logs downtime gap."""
    global SERVER_START_TIME
    SERVER_START_TIME = datetime.now(timezone.utc)

    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                prev_res = await db.execute(
                    text("""
                        SELECT session_id, started_at, last_heartbeat_at, stopped_at
                        FROM server_sessions
                        ORDER BY started_at DESC
                        LIMIT 1
                    """)
                )
                prev = prev_res.mappings().first()
                downtime_seconds = 0
                if prev:
                    last_seen = _ensure_utc(prev["stopped_at"] or prev["last_heartbeat_at"] or prev["started_at"])
                    if last_seen:
                        downtime_seconds = max(0, int((SERVER_START_TIME - last_seen).total_seconds()))
                    if not prev["stopped_at"]:
                        await db.execute(
                            text("""
                                UPDATE server_sessions
                                SET stopped_at = :last_seen, status = 'unclean_stop'
                                WHERE session_id = :sid
                            """),
                            {"last_seen": last_seen, "sid": prev["session_id"]},
                        )
                    if downtime_seconds > 5:
                        await log_activity(
                            db,
                            event_type="server_downtime",
                            actor="system",
                            summary=f"Server recovered after {downtime_seconds}s downtime",
                            details={
                                "downtime_seconds": downtime_seconds,
                                "previous_session_id": prev["session_id"],
                                "recovered_at": SERVER_START_TIME.isoformat(),
                            },
                        )

                await db.execute(
                    text("""
                        INSERT INTO server_sessions (
                            session_id, started_at, last_heartbeat_at, downtime_seconds, status
                        )
                        VALUES (:sid, :now, :now, :downtime, 'running')
                    """),
                    {
                        "sid": CURRENT_SESSION_ID,
                        "now": SERVER_START_TIME,
                        "downtime": downtime_seconds,
                    },
                )

                await log_activity(
                    db,
                    event_type="server_startup",
                    actor="system",
                    summary="Server started and background workers initialized",
                    details={
                        "session_id": CURRENT_SESSION_ID,
                        "started_at": SERVER_START_TIME.isoformat(),
                        "downtime_seconds": downtime_seconds,
                    },
                )
    except Exception as exc:
        logger.warning(f"Failed to record server startup: {exc}")


async def update_server_heartbeat() -> None:
    """Updates last_heartbeat_at for the current server session."""
    try:
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db:
            async with db.begin():
                await db.execute(
                    text("""
                        UPDATE server_sessions
                        SET last_heartbeat_at = :now
                        WHERE session_id = :sid
                    """),
                    {"now": now, "sid": CURRENT_SESSION_ID},
                )
    except Exception as exc:
        logger.debug(f"Heartbeat update skipped: {exc}")


async def record_server_shutdown() -> None:
    """Records graceful server shutdown."""
    try:
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db:
            async with db.begin():
                await db.execute(
                    text("""
                        UPDATE server_sessions
                        SET stopped_at = :now, last_heartbeat_at = :now, status = 'stopped'
                        WHERE session_id = :sid
                    """),
                    {"now": now, "sid": CURRENT_SESSION_ID},
                )
                await log_activity(
                    db,
                    event_type="server_shutdown",
                    actor="system",
                    summary="Server shut down gracefully",
                    details={"session_id": CURRENT_SESSION_ID, "stopped_at": now.isoformat()},
                )
    except Exception as exc:
        logger.warning(f"Failed to record server shutdown: {exc}")
