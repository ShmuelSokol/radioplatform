import logging
import time

from sqlalchemy import event
from sqlalchemy.exc import DisconnectionError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

logger = logging.getLogger(__name__)

SLOW_QUERY_THRESHOLD = 0.5  # seconds

# A pooled connection is only tested before use if it has sat idle this long.
# Testing costs four network round trips to the database (BEGIN, parse, run,
# ROLLBACK), which `pool_pre_ping=True` paid on every single request.
PING_AFTER_IDLE_SECONDS = 15.0

# The database refuses new connections for a few seconds now and then (6 s at the
# 09:31Z restart on 2026-11-18: four requests answered 500 and the scheduler
# missed two rounds). A refused connection is tried again for this long in all.
CONNECT_RETRY_WAITS = (0.3, 0.6, 1.2, 2.4, 3.5)
SLOW_CONNECT_SECONDS = 1.0

# A pooled connection whose link died without a word (no reset, packets simply
# lost) left every call on it waiting until the kernel gave up on the socket: about
# 15.6 minutes. On 2026-11-19 08:23-09:22Z engine start reports, queue reads and
# even GET /asset-types hung 939 s each, and both engine stations showed the wrong
# item with false "engine did not move on" alerts meanwhile. Nothing the app sends
# legitimately takes a minute (VACUUM and index builds use their own connections),
# so a call gets COMMAND_TIMEOUT_SECONDS and the idle-check ping PING_TIMEOUT_SECONDS;
# a connection that ran out of time is thrown away, never handed out again.
# Client-side timers, not server settings, so the pooler is not involved.
COMMAND_TIMEOUT_SECONDS = 60.0
PING_TIMEOUT_SECONDS = 2.0

# Pooled connections that sat idle kept dying without a word: 92 times in 24 h on
# 2026-11-30 the ping after idle ran out of time (2 to 9 an hour, pool 1 to 3 in
# use), and each time one request waited the whole ping time and then for a new
# connection: /playout/{id}/started, /blackouts and /playout-status took 7.4 s.
# Something between the app and the database forgets a link that is silent for a
# few minutes. TCP keepalive sends a probe on a silent link every KEEPALIVE_IDLE
# seconds, so the link is never silent that long, and one that did die is closed by
# the kernel within KEEPALIVE_IDLE + KEEPALIVE_INTERVAL * KEEPALIVE_COUNT seconds,
# so the ping fails at once instead of waiting. The ping's own limit came down from
# 5 s to 2 s (a live link answers SELECT 1 in a few ms).
KEEPALIVE_IDLE = 30
KEEPALIVE_INTERVAL = 10
KEEPALIVE_COUNT = 3


def keep_alive(conn) -> bool:
    """Switches TCP keepalive on for one asyncpg connection. False when the socket
    cannot be reached (never a reason to refuse the connection)."""
    import socket

    try:
        transport = getattr(conn, "_transport", None)
        sock = transport.get_extra_info("socket") if transport is not None else None
        if sock is None:
            return False
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", KEEPALIVE_IDLE), ("TCP_KEEPINTVL", KEEPALIVE_INTERVAL),
                            ("TCP_KEEPCNT", KEEPALIVE_COUNT)):
            if hasattr(socket, name):  # Linux names; macOS spells the first differently
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
        return True
    except Exception as e:
        logger.warning("Could not switch TCP keepalive on for a database connection: %s", e)
        return False

_POSTGRES = settings.DATABASE_URL.startswith("postgresql")


async def _connect(*args, **kwargs):
    """Opens one database connection; a refused or dropped attempt is repeated."""
    import asyncio

    import asyncpg

    started = time.monotonic()
    attempt = 0
    while True:
        try:
            conn = await asyncpg.connect(*args, **kwargs)
            break
        except (OSError, asyncpg.exceptions.CannotConnectNowError, asyncpg.exceptions.ConnectionDoesNotExistError) as e:
            if attempt >= len(CONNECT_RETRY_WAITS):
                raise
            logger.warning(
                "Database connection attempt %d failed (%s: %s); trying again in %.1f s",
                attempt + 1, type(e).__name__, e, CONNECT_RETRY_WAITS[attempt],
            )
            await asyncio.sleep(CONNECT_RETRY_WAITS[attempt])
            attempt += 1
    keep_alive(conn)
    took = time.monotonic() - started
    if took >= SLOW_CONNECT_SECONDS:
        logger.warning(
            "SLOW CONNECT (%.3fs) after %d failed attempt(s) | %s | loop held %.1f s of it | for %s",
            took, attempt, pool_state(), _loop_held(started), _asked_by(),
        )
    return conn


# No server_settings at connect: the Supabase pooler refuses any startup
# parameter it does not know ("unsupported startup parameter: jit" stopped every
# connection of the 11:14Z deploy on 2026-11-18). A session SET would not stick
# either, since the pooler hands each transaction to any database connection.
# tests/test_pooler_startup.py keeps it that way.

# The pool keeps this many connections open. With the default (5) every request
# beyond five at once opened a connection of its own, about 2 s each, and threw it
# away afterwards: three stations' engines, the scheduler, air watch and a few
# open pages are more than five.
# The database allows 60 connections in all (max_connections, 2026-11-18), shared
# with Supabase's own services, and during a deploy the old and the new process
# run side by side: 10 + 4 + about 3 one-off connections each stays well inside.
POOL_SIZE = 10
MAX_OVERFLOW = 4

def connect_args(postgres: bool) -> dict:
    args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}
    if postgres:
        args |= {"async_creator_fn": _connect, "command_timeout": COMMAND_TIMEOUT_SECONDS}
    return args


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.APP_DEBUG,
    # A replaced connection pays for looking up the enum and JSON types again
    # (0.6 to 2 s on the live database), so connections are kept half an hour.
    # One that went stale meanwhile is caught by the ping after idle below.
    pool_recycle=1800,
    # Reuse the most recently used connection so it stays warm and the rest age out.
    pool_use_lifo=True,
    **({"pool_size": POOL_SIZE, "max_overflow": MAX_OVERFLOW} if _POSTGRES else {}),
    connect_args=connect_args(_POSTGRES),
)


def pool_state() -> str:
    """"pool 7 in use of 10, 0 extra" for log lines."""
    try:
        pool = engine.pool
        return f"pool {pool.checkedout()} in use of {pool.size()}, {max(pool.overflow(), 0)} extra"
    except Exception:
        return "pool unknown"


def _loop_held(since: float) -> float:
    try:
        from app.core import loop_watch

        return loop_watch.stalled_since(since)
    except Exception:
        return 0.0


@event.listens_for(engine.sync_engine, "checkin")
def _mark_idle(dbapi_conn, connection_record):
    connection_record.info["idle_since"] = time.monotonic()


@event.listens_for(engine.sync_engine, "checkout")
def _ping_if_idle(dbapi_conn, connection_record, connection_proxy):
    idle_since = connection_record.info.get("idle_since")
    if idle_since is None or time.monotonic() - idle_since < PING_AFTER_IDLE_SECONDS:
        return
    try:
        _ping(dbapi_conn)
    except Exception as e:
        # Tells the pool to throw this connection away and hand out a fresh one.
        logger.warning(
            "Stale pooled database connection thrown away (%s) after %.0f s idle; %s",
            type(e).__name__, time.monotonic() - idle_since, pool_state(),
        )
        raise DisconnectionError("stale pooled connection") from e


def _ping(dbapi_conn) -> None:
    """One round trip, PING_TIMEOUT_SECONDS at most. The driver's own ping has no
    time limit of its own: on a link that died silently it waited 15.6 minutes."""
    driver = getattr(dbapi_conn, "driver_connection", None)
    if driver is None or not hasattr(driver, "fetchval"):
        dbapi_conn.ping()  # SQLite in tests
        return
    from sqlalchemy.util import await_only

    await_only(driver.fetchval("SELECT 1", timeout=PING_TIMEOUT_SECONDS))


@event.listens_for(engine.sync_engine, "handle_error")
def _discard_timed_out(context):
    """A call that ran out of time leaves its connection in an unknown state (its
    link is most likely dead): count it as a disconnect so the pool drops it."""
    if isinstance(context.original_exception, TimeoutError):
        logger.warning(
            "Database call ran out of time (%.0f s); its connection is thrown away | for %s | %s",
            COMMAND_TIMEOUT_SECONDS, _asked_by(), pool_state(),
        )
        context.is_disconnect = True

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Slow query logging — logs any query taking > 500ms
@event.listens_for(engine.sync_engine, "before_cursor_execute")
def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    conn.info["query_start_time"] = time.monotonic()


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    start = conn.info.pop("query_start_time", None)
    if start is None:
        return
    elapsed = time.monotonic() - start
    if elapsed >= SLOW_QUERY_THRESHOLD:
        # Parameter values are left out: they hold emails and phone numbers, and bug
        # reports copy this log. Only how many there were is kept.
        # "loop held" is how much of the wait was this process busy with other
        # work (see app/core/loop_watch.py), not the database
        logger.warning(
            "SLOW QUERY (%.3fs): %s | params=%s | for %s | loop held %.1f s of it | %s",
            elapsed,
            _shown(statement),
            _redacted_params(parameters, executemany),
            _asked_by(),
            _loop_held(start),
            pool_state(),
        )


def _shown(statement: str) -> str:
    """The start and the end of a statement. The start alone (the column list)
    did not say which query it was: the WHERE and ORDER BY are at the end."""
    statement = " ".join(statement.split())
    if len(statement) <= 800:
        return statement
    return f"{statement[:500]} ... {statement[-300:]}"


def _asked_by() -> str:
    """The request the query ran for, or "background"."""
    try:
        from app.core.log_buffer import request_path_var

        return request_path_var.get() or "background"
    except Exception:
        return "unknown"


def _redacted_params(parameters, executemany: bool) -> str | None:
    if not parameters:
        return None
    if executemany and isinstance(parameters, (list, tuple)):
        return f"<{len(parameters)} rows hidden>"
    try:
        return f"<{len(parameters)} hidden>"
    except TypeError:
        return "<hidden>"
