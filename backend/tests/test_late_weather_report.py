"""KBR Jerusalem, 2026-11-20 to 12-10: weather aired once in three weeks. Each hour's
time check and weather are queued 48 hours ahead, and Jerusalem's report was made only
the evening before, so every hour was queued with its time check alone; an hour counted
as done once its time check was queued, so the report, when it came, was never added.
Now a report that exists by a later top-up goes in right behind those time checks."""
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.config import settings
from app.models.asset import Asset
from app.models.queue_entry import QueueEntry
from app.models.station import Station
from app.services.queue_replenish_service import LATE_WEATHER_MARGIN, QueueReplenishService


async def _setup(db, **config):
    cfg = {"hourly_time_announcement": True, "weather_enabled": True, "weather_interval_minutes": 60,
           "weather_region": "jerusalem", **config}
    station = Station(id=uuid.uuid4(), name="TEST Jerusalem", timezone="Asia/Jerusalem", is_active=True,
                      automation_config=cfg)
    clock = Asset(id=uuid.uuid4(), title="Time", duration=5.0, file_path="t.mp3",
                  asset_type="jingle", category="time_announcement")
    weather = Asset(id=uuid.uuid4(), title="Jerusalem weather", duration=40.0, file_path="w.mp3",
                    asset_type="spot", category="weather_spot")
    ident = Asset(id=uuid.uuid4(), title="Station ID", duration=6.0, file_path="i.mp3",
                  asset_type="jingle", category="hourly_id")
    db.add_all([station, clock, weather, ident])
    await db.commit()
    return station, clock, weather, ident


async def _hourly(db, station, clock, weather):
    """The hourly pass with the day's report present (`weather`) or not yet made (None)."""
    with patch("app.services.weather_spot_service.get_or_create_weather_spot_assets",
               new=AsyncMock(return_value=(clock, weather))), \
         patch("app.services.weather_spot_service.find_time_clip_asset", new=AsyncMock(return_value=clock)), \
         patch("app.services.weather_spot_service.find_weather_spot_asset", new=AsyncMock(return_value=weather)):
        svc = QueueReplenishService(db, station.id)
        svc.max_pos = 0
        await svc._load_automation_config()
        await svc._schedule_hourly_announcements()
        await db.commit()


async def _groups(db, station):
    rows = (await db.execute(
        select(QueueEntry.preempt_at, QueueEntry.position, Asset.category)
        .join(Asset, Asset.id == QueueEntry.asset_id)
        .where(QueueEntry.station_id == station.id, QueueEntry.status == "pending")
        .order_by(QueueEntry.position)
    )).all()
    out = defaultdict(list)
    for at, _, category in rows:
        out[(at if at.tzinfo else at.replace(tzinfo=UTC)).replace(second=0, microsecond=0)].append(category)
    return out


@pytest.mark.asyncio
async def test_a_report_made_after_the_hours_were_queued_is_added_behind_their_time_checks(db_session, monkeypatch):
    monkeypatch.setattr(type(settings), "supabase_storage_enabled", property(lambda self: True))
    station, clock, weather, ident = await _setup(db_session)
    await _hourly(db_session, station, clock, None)  # the report is not made yet
    before = await _groups(db_session, station)
    assert len(before) >= 46 and all(g == ["time_announcement"] for g in before.values())
    # A time check this close to airing is left as it is (the other test), so a run
    # just before the hour does not count that hour (main CI 2026-12-22 02:58Z)
    near = datetime.now(UTC) + LATE_WEATHER_MARGIN + timedelta(minutes=1)
    # something else queued in an hour's group meanwhile (the station ID)
    first = min(at for at in before if at > near)
    db_session.add(QueueEntry(id=uuid.uuid4(), station_id=station.id, asset_id=ident.id, position=9999,
                              status="pending", preempt_at=first, timing_mode="hard"))
    await db_session.commit()

    await _hourly(db_session, station, clock, weather)  # the report exists now
    after = await _groups(db_session, station)
    assert set(after) == set(before)  # no new hours, just the weather
    for at, cats in after.items():
        if at <= near:
            continue
        assert cats[:2] == ["time_announcement", "weather_spot"], (at, cats)
        assert cats.count("weather_spot") == 1
    assert after[first] == ["time_announcement", "weather_spot", "hourly_id"]

    await _hourly(db_session, station, clock, weather)  # and again: nothing doubles
    assert await _groups(db_session, station) == after


@pytest.mark.asyncio
async def test_no_late_weather_when_the_station_has_weather_off_or_the_hour_is_about_to_air(db_session, monkeypatch):
    monkeypatch.setattr(type(settings), "supabase_storage_enabled", property(lambda self: True))
    station, clock, weather, _ = await _setup(db_session, weather_enabled=False)
    await _hourly(db_session, station, clock, None)
    await _hourly(db_session, station, clock, weather)
    assert all(g == ["time_announcement"] for g in (await _groups(db_session, station)).values())

    # weather on, but a time check due within two minutes is left as it is
    station.automation_config = {**station.automation_config, "weather_enabled": True}
    await db_session.commit()
    soon = (datetime.now(UTC) + timedelta(seconds=60)).replace(second=0, microsecond=0)
    db_session.add(QueueEntry(id=uuid.uuid4(), station_id=station.id, asset_id=clock.id, position=1,
                              status="pending", preempt_at=soon, timing_mode="hard"))
    await db_session.commit()
    await _hourly(db_session, station, clock, weather)
    groups = await _groups(db_session, station)
    assert groups[soon] == ["time_announcement"]
    assert sum(1 for g in groups.values() if "weather_spot" in g) >= 46
