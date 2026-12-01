"""Old finished queue rows are cleared out (app/services/queue_history.py).

Production's queue table reached 1,025,701 rows with 1,863 waiting (2026-12-01); the
rewrites at every song change were the whole slow-query log. The clean-up must take
only finished history past the kept days and never a waiting, on-air or recent row,
and must stay off until it is switched on.
"""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.models.asset import Asset
from app.models.queue_entry import QueueEntry
from app.models.station import Station
from app.services import queue_history


async def _setup(db):
    st = Station(id=uuid.uuid4(), name="Main", timezone="America/New_York", automation_config={})
    a = Asset(id=uuid.uuid4(), title="Song", duration=200.0, file_path="https://cdn.example.com/s.mp3",
              asset_type="music")
    db.add_all([st, a])
    await db.flush()
    return st, a


def _row(st, a, status, made_days_ago, started_days_ago=None, due_days_ago=None, **kw):
    now = datetime.now(UTC)
    return QueueEntry(
        id=uuid.uuid4(), station_id=st.id, asset_id=a.id, position=kw.pop("position", 1), status=status,
        created_at=now - timedelta(days=made_days_ago),
        started_at=None if started_days_ago is None else now - timedelta(days=started_days_ago),
        preempt_at=None if due_days_ago is None else now - timedelta(days=due_days_ago), **kw,
    )


@pytest.mark.asyncio
async def test_only_old_finished_rows_go(db_session):
    st, a = await _setup(db_session)
    keep = {
        "waiting": _row(st, a, "pending", 40),
        "waiting, due long ago": _row(st, a, "pending", 40, due_days_ago=35),
        "on air": _row(st, a, "playing", 40, started_days_ago=0),
        "played yesterday": _row(st, a, "played", 2, started_days_ago=1),
        "played 29 days ago": _row(st, a, "played", 30, started_days_ago=29),
        "queued long ago, aired last week": _row(st, a, "played", 60, started_days_ago=6),
        "skipped last week": _row(st, a, "skipped", 8, due_days_ago=7),
        "sponsorship skipped for next week": _row(st, a, "cancelled", 40, due_days_ago=-7, source="ad_slot"),
        "never aired, made yesterday": _row(st, a, "played", 1),
    }
    go = {
        "played 31 days ago": _row(st, a, "played", 32, started_days_ago=31),
        "skipped 40 days ago": _row(st, a, "skipped", 41, due_days_ago=40),
        "sponsorship skipped 40 days ago": _row(st, a, "cancelled", 41, due_days_ago=40, source="ad_slot"),
        "never aired, made 3 days ago": _row(st, a, "played", 3),
        "never aired, made in the 11-20 burst": _row(st, a, "played", 11),
    }
    db_session.add_all([*keep.values(), *go.values()])
    await db_session.commit()

    assert await queue_history.count_old(db_session, 30) == len(go)
    assert await queue_history.prune_batch(db_session, 30) == len(go)
    left = set((await db_session.execute(select(QueueEntry.id))).scalars().all())
    for name, row in keep.items():
        assert row.id in left, f"removed: {name}"
    for name, row in go.items():
        assert row.id not in left, f"kept: {name}"
    assert await queue_history.prune_batch(db_session, 30) == 0


@pytest.mark.asyncio
async def test_small_batches_until_done(db_session):
    st, a = await _setup(db_session)
    db_session.add_all([_row(st, a, "played", 50, started_days_ago=45, position=i) for i in range(25)])
    db_session.add(_row(st, a, "pending", 50))
    await db_session.commit()
    assert await queue_history.prune_batch(db_session, 30, batch=10) == 10
    assert await queue_history.prune_batch(db_session, 30, batch=10) == 10
    assert await queue_history.prune_batch(db_session, 30, batch=10) == 5
    rows = (await db_session.execute(select(QueueEntry.status))).scalars().all()
    assert rows == ["pending"]


@pytest.mark.asyncio
async def test_a_tiny_setting_still_keeps_a_week(db_session):
    """QUEUE_HISTORY_KEEP_DAYS=1 by mistake must not empty today's Sponsors tab."""
    st, a = await _setup(db_session)
    recent = _row(st, a, "played", 4, started_days_ago=3)
    db_session.add(recent)
    await db_session.commit()
    assert await queue_history.prune_batch(db_session, 1) == 0


def test_off_unless_switched_on():
    assert settings.QUEUE_HISTORY_KEEP_DAYS == 0


@pytest.mark.asyncio
async def test_loop_removes_nothing_while_off(db_session, monkeypatch):
    st, a = await _setup(db_session)
    db_session.add(_row(st, a, "played", 50, started_days_ago=45))
    await db_session.commit()
    called = []

    async def no_prune(*args, **kw):
        called.append(args)
        return 0

    monkeypatch.setattr(queue_history, "prune_all", no_prune)
    monkeypatch.setattr(queue_history, "FIRST_RUN_AFTER_SECONDS", 0)
    monkeypatch.setattr(queue_history, "EVERY_SECONDS", 3600)
    monkeypatch.setattr(settings, "QUEUE_HISTORY_KEEP_DAYS", 0)
    task = asyncio.get_running_loop().create_task(queue_history.prune_loop())
    await asyncio.sleep(0.3)
    task.cancel()
    assert called == []

    monkeypatch.setattr(settings, "QUEUE_HISTORY_KEEP_DAYS", 30)
    task = asyncio.get_running_loop().create_task(queue_history.prune_loop())
    await asyncio.sleep(0.3)
    task.cancel()
    assert called == [(30,)]


def test_tidy_is_decided_by_the_table_not_by_one_run():
    """A restart in the middle of a big clean-up leaves the last run few rows to remove;
    the indexes are still as large as before and must still be rebuilt."""
    from app.services.queue_history import bloated

    mb = 1024 * 1024
    assert bloated(95 * mb, 135_000)          # after the big clean-up: 700 bytes a row
    assert not bloated(87 * mb, 1_025_000)    # before it: 85 bytes a row, nothing to gain
    assert not bloated(13 * mb, 135_000)      # rebuilt
    assert not bloated(5 * mb, 100)           # a small table is never worth it
