"""Clears old history out of the queue table, so the queue stays quick.

`queue_entries` keeps every row ever queued. On 2026-12-01 production held 1,025,701
rows of which 1,863 were waiting: the rest is history that no screen reads (what aired
is in `play_logs`, which this never touches), and 757,222 of them were made in one day
(2026-11-20, the engine asking for the next item every second during the first
Shabbos) and never aired at all. Every song change rewrites the waiting rows and each
write has to keep the indexes of the whole table: the slow-query log of 11-30 was
almost only those updates (1.4 to 2.8 s).

Off until `QUEUE_HISTORY_KEEP_DAYS` is set (0 = keep everything): removing rows from
production is Shmuel's decision. When on, once a day:
- rows that finished (played, skipped, cancelled) and are older than the kept days go;
- rows marked played that never started (no `started_at`) go after NEVER_AIRED_DAYS.
Waiting and on-air rows are never touched. It deletes BATCH rows at a time with a
pause between, so no statement holds the table and the scheduler is not kept waiting.

Nothing reads finished queue rows older than a day or two: the Sponsor panel and the
Sponsors tab read today's, the station-ID spacing the last hours, missed plays use
play_logs (14 days). 30 days kept is far more than any of them.
"""
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select, text

from app.config import settings
from app.models.queue_entry import QueueEntry

logger = logging.getLogger(__name__)

FINISHED = ("played", "skipped", "cancelled")
NEVER_AIRED_DAYS = 2
BATCH = 2000
PAUSE_SECONDS = 1.0
FIRST_RUN_AFTER_SECONDS = 600
EVERY_SECONDS = 24 * 3600
MIN_KEEP_DAYS = 7  # a smaller setting is read as this: today's screens must never lose rows


def _old(now: datetime, keep_days: int):
    keep_days = max(keep_days, MIN_KEEP_DAYS)
    cutoff = now - timedelta(days=keep_days)
    never_aired_cutoff = now - timedelta(days=NEVER_AIRED_DAYS)
    return and_(
        QueueEntry.status.in_(FINISHED),
        or_(
            # Aired, or was due, before the kept days
            and_(QueueEntry.created_at < cutoff,
                 or_(QueueEntry.started_at.is_(None), QueueEntry.started_at < cutoff),
                 or_(QueueEntry.preempt_at.is_(None), QueueEntry.preempt_at < cutoff)),
            # Marked played without ever starting: not a play, nothing shows it
            and_(QueueEntry.status == "played", QueueEntry.started_at.is_(None),
                 QueueEntry.created_at < never_aired_cutoff,
                 or_(QueueEntry.preempt_at.is_(None), QueueEntry.preempt_at < never_aired_cutoff)),
        ),
    )


async def count_old(db, keep_days: int, now: datetime | None = None) -> int:
    """How many rows a clean-up would remove (changes nothing)."""
    now = now or datetime.now(UTC)
    return (await db.execute(select(func.count()).select_from(QueueEntry).where(_old(now, keep_days)))).scalar() or 0


async def prune_batch(db, keep_days: int, now: datetime | None = None, batch: int = BATCH) -> int:
    """Removes up to `batch` old finished rows and commits. Returns how many went."""
    now = now or datetime.now(UTC)
    ids = (await db.execute(select(QueueEntry.id).where(_old(now, keep_days)).limit(batch))).scalars().all()
    if not ids:
        return 0
    await db.execute(
        delete(QueueEntry).where(QueueEntry.id.in_(ids), QueueEntry.status.in_(FINISHED))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return len(ids)


async def prune_all(keep_days: int, pause: float = PAUSE_SECONDS, batch: int = BATCH) -> int:
    from app.db.engine import async_session_factory

    total = 0
    while True:
        async with async_session_factory() as db:
            gone = await prune_batch(db, keep_days, batch=batch)
        total += gone
        if gone < batch:
            return total
        await asyncio.sleep(pause)


TIDY_AFTER_ROWS = 50_000
# Indexes of a healthy table are about 90 bytes a row; far more means they are mostly
# empty pages left by a big clean-up
BLOATED_INDEX_BYTES_PER_ROW = 300
BLOATED_INDEX_MIN_BYTES = 20 * 1024 * 1024


def bloated(index_bytes: int, rows: int) -> bool:
    return index_bytes >= BLOATED_INDEX_MIN_BYTES and index_bytes > BLOATED_INDEX_BYTES_PER_ROW * max(rows, 1)


async def needs_tidy() -> bool:
    """A backend restart in the middle of a big clean-up leaves the last run with only a
    few rows to remove, so "this run removed many rows" never comes true and the indexes
    stay as large as they were. The table itself says whether it needs tidying."""
    from app.db.engine import async_session_factory

    if not settings.DATABASE_URL.startswith("postgresql"):
        return False
    async with async_session_factory() as db:
        index_bytes = (await db.execute(text("SELECT pg_indexes_size('queue_entries')"))).scalar() or 0
        rows = (await db.execute(select(func.count()).select_from(QueueEntry))).scalar() or 0
    return bloated(int(index_bytes), int(rows))


async def tidy_table() -> str | None:
    """After a big clean-up the indexes are still as large as before (their pages are
    only emptier), so they still do not fit in the database's memory. VACUUM hands
    the space back for reuse and REINDEX ... CONCURRENTLY builds the indexes small
    again without stopping reads or writes. Returns the sizes for the log."""
    import asyncpg

    if not settings.DATABASE_URL.startswith("postgresql"):
        return None
    dsn = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn, statement_cache_size=0)
    size = ("SELECT pg_size_pretty(pg_table_size('queue_entries')) || ' table, ' || "
            "pg_size_pretty(pg_indexes_size('queue_entries')) || ' indexes'")
    try:
        await conn.execute("SET statement_timeout = '15min'")
        before = await conn.fetchval(size)
        await conn.execute("VACUUM (ANALYZE) queue_entries")
        try:
            await conn.execute("REINDEX TABLE CONCURRENTLY queue_entries")
        except Exception as e:
            logger.warning("Queue history: indexes not rebuilt (%s); they shrink as they are reused", e)
        return f"{before} before, {await conn.fetchval(size)} after"
    finally:
        await conn.close()


async def prune_loop() -> None:
    """Started with the app. Does nothing while QUEUE_HISTORY_KEEP_DAYS is 0."""
    await asyncio.sleep(FIRST_RUN_AFTER_SECONDS)
    while True:
        keep_days = settings.QUEUE_HISTORY_KEEP_DAYS
        try:
            if keep_days > 0:
                gone = await prune_all(keep_days)
                logger.info("Queue history: %d old finished rows removed (keeping %d days)",
                            gone, max(keep_days, MIN_KEEP_DAYS))
                if gone >= TIDY_AFTER_ROWS or await needs_tidy():
                    logger.info("Queue history: table tidied, %s", await tidy_table())
            else:
                from app.db.engine import async_session_factory

                async with async_session_factory() as db:
                    would = await count_old(db, 30)
                    total = (await db.execute(select(func.count()).select_from(QueueEntry))).scalar() or 0
                if would > 50_000:
                    logger.warning(
                        "Queue history: %d of %d queue rows are old history nothing reads; the clean-up is "
                        "off (QUEUE_HISTORY_KEEP_DAYS=0)", would, total)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Queue history clean-up failed: %s", e)
        await asyncio.sleep(EVERY_SECONDS)
