"""Timed items whose time is long gone never air.

Sun 2026-11-29: the database stopped answering from 9:47 AM to 3:32 PM ET. Both engines
kept to their emergency music, as they should. When the backend came back, both aired
the whole day's backlog of timed items back to back for about two minutes. Main got its
10 AM to 3 PM time checks, weather, station IDs and sponsorships, and Jerusalem its 5 to
10 PM. pick_next step 1 (and the browser player's pick) hands out every pending timed
item whose time has come, however old.

Now every scheduler pass (both players) closes the ones that are past saving, and both
picks pass over them in the meantime:

- A hard item more than HARD_STALE_SECONDS late (the timed lane's own window,
  playout_engine.MISSED_HAND_OVER_SECONDS). "The time is 10 AM" at 3:32 PM must never air.
- A soft item (a sponsorship break that waits for the song) more than
  SOFT_STALE_SECONDS late.
- Neither while it is still waiting behind the item that was on air when it came due
  (a shiur or story, or the rest of one paused by a time check): soft breaks wait for
  its end, and so do hard items on a station set to "wait" or "sponsorships wait for
  talks". Never more than SOFT_STALE_MAX late.
- Neither while its own break is airing. A group shares one time, and the last of a
  6-minute hour block starts 6 minutes after its time.

Sponsorship plays (`ad_slot`) become "cancelled", as the Sponsor panel's Skip, so the
planner does not put them back. Everything else becomes "skipped". Neither is in the play
log, so the sponsor portal counts each one as a missed play (sponsor_delivery). Not
touched: operator items, blackout silence, the Shabbos ending item, resume entries, and
anything during a live show (close_timed_lost_to_live_show deals with those).
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.queue_entry import RESUME_PREFIX, QueueEntry, is_soft_timed

logger = logging.getLogger(__name__)

HARD_STALE_SECONDS = 300.0
SOFT_STALE_SECONDS = 10 * 60.0
SOFT_STALE_MAX = 3 * 3600.0
# The item on air when a soft item came due: started up to this long after its time
# still counts as "the item it waits for" (the pass that sees it due runs every few seconds)
WAITED_FOR_GRACE = timedelta(seconds=90)
# It ended at most this long ago: the soft item is on its way to air now
JUST_ENDED = timedelta(minutes=5)
# One item of the same break started this recently: the break is airing
BREAK_AIRING = timedelta(minutes=30)
# Dropping this many at once is an outage's backlog: one alert says so
ALERT_AT = 3

_KEEP_SOURCES = ("manual", "request", "loop", "shabbos_end", "live")


def _aware(t: datetime | None) -> datetime | None:
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


async def find_stale(db: AsyncSession, station_id, now: datetime | None = None, engine: bool | None = None) -> list[QueueEntry]:
    """The pending timed entries of this station that must not air any more. Read only."""
    from app.config import settings
    from app.services.hour_fit import on_air_until

    now = _aware(now or datetime.now(UTC))
    if engine is None:
        engine = settings.engine_drives(station_id)
    candidates = (await db.execute(
        select(QueueEntry)
        .options(joinedload(QueueEntry.asset))
        .where(
            QueueEntry.station_id == station_id,
            QueueEntry.status == "pending",
            QueueEntry.preempt_at.isnot(None),
            QueueEntry.preempt_at <= now - timedelta(seconds=HARD_STALE_SECONDS),
        )
    )).unique().scalars().all()
    candidates = [
        e for e in candidates
        if (e.source or "") not in _KEEP_SOURCES
        and not (e.source or "").startswith(RESUME_PREFIX)
        and not (e.asset is not None and (e.asset.asset_type or "") == "silence")
    ]
    if not candidates:
        return []

    # Breaks that are airing: an item of the same time started lately
    times = {_aware(e.preempt_at) for e in candidates}
    started = (await db.execute(
        select(QueueEntry.preempt_at).where(
            QueueEntry.station_id == station_id,
            QueueEntry.preempt_at.in_(list(times)),
            QueueEntry.started_at.isnot(None),
            QueueEntry.started_at >= now - BREAK_AIRING,
        )
    )).scalars().all()
    airing = {_aware(t) for t in started}

    # The item on air, or the one that just ended (the browser player marks it played
    # just before it picks what follows)
    playing = (await db.execute(
        select(QueueEntry)
        .options(joinedload(QueueEntry.asset))
        .where(QueueEntry.station_id == station_id, QueueEntry.status.in_(["playing", "played"]),
               QueueEntry.started_at.isnot(None))
        .order_by(QueueEntry.started_at.desc())
        .limit(1)
    )).unique().scalar_one_or_none()
    # A talk paused by a timed item comes back as a pending resume entry; what came due
    # while it was on air waits for the rest of it (made when the pause began)
    paused = (await db.execute(
        select(QueueEntry.position, QueueEntry.created_at).where(
            QueueEntry.station_id == station_id, QueueEntry.status == "pending",
            QueueEntry.source.like(f"{RESUME_PREFIX}%"),
        )
    )).all()
    on_air_from = on_air_end = None
    if playing is not None and playing.started_at is not None:
        from app.models.queue_entry import aired_from

        on_air_from = _aware(aired_from(playing) if engine else playing.started_at)
        on_air_end = _aware(on_air_until(playing, engine))

    def waits_behind_talk(e, at) -> bool:
        """Still waiting, on purpose, behind the item that was on air when it came due:
        a soft break waits for the end of the shiur, and a station set to "wait"
        (long_items) or "sponsorships wait for talks" holds hard items for it too."""
        if on_air_from is not None and on_air_end is not None \
                and on_air_from <= at + WAITED_FOR_GRACE and on_air_end >= now - JUST_ENDED:
            return True
        return any(
            pos is not None and e.position is not None and pos < e.position
            and made is not None and _aware(made) >= at - WAITED_FOR_GRACE
            for pos, made in paused
        )

    stale = []
    for e in candidates:
        at = _aware(e.preempt_at)
        if at in airing:
            continue
        late = (now - at).total_seconds()
        if is_soft_timed(e) and late <= SOFT_STALE_SECONDS:
            continue
        if late <= SOFT_STALE_MAX and waits_behind_talk(e, at):
            continue
        stale.append(e)
    return stale


async def stale_ids(db: AsyncSession, station_id, now: datetime | None = None) -> set[str]:
    """For the picks: ids to pass over until the next pass closes them. Read only."""
    return {str(e.id) for e in await find_stale(db, station_id, now)}


async def skip_stale_timed(db: AsyncSession, station, now: datetime | None = None) -> list[str]:
    """Close this station's stale timed items. Run on every scheduler pass, both players.
    Returns the ids closed. Does not commit."""
    if (station.automation_config or {}).get("live_show_id"):
        return []
    now = _aware(now or datetime.now(UTC))
    stale = await find_stale(db, station.id, now)
    if not stale:
        return []
    for e in stale:
        e.status = "cancelled" if e.source == "ad_slot" else "skipped"
    await db.flush()
    first = min(_aware(e.preempt_at) for e in stale)
    last = max(_aware(e.preempt_at) for e in stale)
    logger.warning(
        "Station %s: %d timed item(s) due %s to %s are too late to air and are closed (%s)",
        station.id, len(stale), first.isoformat(), last.isoformat(),
        ", ".join(f"{e.asset.title if e.asset else e.asset_id} @ {_aware(e.preempt_at).isoformat()}" for e in stale[:12]),
    )
    if len(stale) >= ALERT_AT:
        try:
            from app.services.alert_service import create_alert

            sponsorships = sum(1 for e in stale if e.source == "ad_slot")
            await create_alert(
                db, "playback_gap", "warning",
                f"{station.name}: {len(stale)} timed items too late to air",
                f"{len(stale)} time checks, weather, station IDs or sponsorships due between "
                f"{first.strftime('%H:%M')} and {last.strftime('%H:%M')} UTC came too late (the "
                "station was off its schedule, e.g. the database did not answer) and were left "
                f"out instead of playing back to back. {sponsorships} of them are sponsorship "
                "plays; they show as missed plays for their sponsors.",
                station_id=station.id,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not raise the stale timed items alert: %s", e)
    return [str(e.id) for e in stale]
