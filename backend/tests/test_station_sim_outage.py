"""Station simulator: hours with the database down, then back (2026-11-29).

Sun 2026-11-29: Supabase stopped answering from 9:47 AM to 3:32 PM ET. Both engines
kept to their emergency music, as they should. When it came back, they aired the whole
day's backlog of timed items back to back: every time check, weather, station ID and
sponsorship from 10 AM to 3 PM. Here Main loses its backend for three and a half hours:

- the engine's asks and start reports get no answer;
- the scheduler's passes fail;
- then everything answers again.

What was due more than a few minutes before the return must not air. The sponsorships
among them are closed as missed, and the station is back on its clock at once.

    cd backend && SIM_LONG=1 uv run pytest tests/test_station_sim_outage.py -v
"""
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models.queue_entry import QueueEntry
from tests.sim.run import simulate
from tests.sim.stations import MAIN

NY = ZoneInfo("America/New_York")
EXPORT = Path(__file__).parent / "sim" / "fixtures" / "stations-2026-11-19.json"
pytestmark = [
    pytest.mark.skipif(os.environ.get("SIM_LONG") != "1", reason="simulator scenarios: SIM_LONG=1"),
    pytest.mark.asyncio,
]


def at(h, m, s=0, day=19):
    return datetime(2026, 11, day, h, m, s, tzinfo=NY)


class DownBackend:
    """What the engine reaches while the database does not answer: nothing."""

    async def next(self, given):
        return None

    async def started(self, entry_id, lane, at):
        return None


async def test_after_hours_of_database_outage_the_backlog_does_not_air(tmp_path):
    down_at, up_at = at(10, 2), at(13, 32)
    seen = {}

    async def down(sim):
        sim._real_pass = sim.scheduler_pass

        async def failing_pass():
            sim.passes += 1  # the loop runs; every query times out

        sim.scheduler_pass = failing_pass
        for eng in sim.engines.values():
            eng.backend = DownBackend()

    async def up(sim):
        sim.scheduler_pass = sim._real_pass
        for eng in sim.engines.values():
            eng.backend = None

    async def look(sim):
        async with sim.Session() as db:
            rows = (await db.execute(select(QueueEntry).options(joinedload(QueueEntry.asset)).where(
                QueueEntry.station_id == uuid.UUID(MAIN), QueueEntry.preempt_at.isnot(None),
                QueueEntry.preempt_at >= down_at.astimezone(UTC).replace(tzinfo=None),
                QueueEntry.preempt_at < up_at.astimezone(UTC).replace(tzinfo=None)))).unique().scalars().all()
        seen["outage_rows"] = [(r.status, r.source, r.asset.title if r.asset else "", r.preempt_at) for r in rows]

    _, result = await simulate(
        EXPORT, at(9, 50), 4.5, ["main"], tmp_path, quiet_pass=12.0,
        events=[(down_at, down), (up_at, up), (at(14, 15), look)],
    )
    print(result.report())
    up_t = up_at.timestamp()

    def due(r):
        p = r.preempt_at
        return (p if p.tzinfo else p.replace(tzinfo=UTC)).timestamp()

    after = [r for r in result.rows if r.start >= up_t and r.preempt_at is not None]
    # A hard item airs within the timed lane's 5 minutes or not at all; a sponsorship
    # break (soft) within 10 minutes of its time
    late = [f"{r.title} due {datetime.fromtimestamp(due(r), NY):%H:%M} aired "
            f"{datetime.fromtimestamp(r.start, NY):%H:%M:%S}"
            for r in after if r.start - due(r) > (630 if r.source == "ad_slot" else 330)]
    assert not late, late

    # The day's breaks were there to miss, and none of them is still waiting to air
    outage = seen["outage_rows"]
    assert len(outage) >= 20, outage
    assert not [o for o in outage if o[0] == "pending"], [o for o in outage if o[0] == "pending"]
    assert all(o[0] in ("skipped", "cancelled", "played") for o in outage), outage
    # Main's sponsorships sit in its program blocks; none of the day's aired, so each is a
    # missed play for its sponsor (not in the play log), and none comes back
    long_gone = (up_at - timedelta(minutes=10)).astimezone(UTC).replace(tzinfo=None)
    sponsorships = [o for o in outage if "SPONSOR" in o[2] and o[3] < long_gone]
    assert len(sponsorships) >= 10 and not [o for o in sponsorships if o[0] == "played"], sponsorships

    # Back on its clock: the 2 PM time check on its second, and music, not emergency, after the return
    two = [r for r in result.rows if r.preempt_at is not None and abs(due(r) - at(14, 0).timestamp()) < 1
           and r.lane == "timed"]
    assert two and abs(two[0].start - at(14, 0).timestamp()) <= 1.0, [(r.title, r.start) for r in two]
    emergency = [r for r in result.rows if r.lane == "emergency" and r.start > up_t + 60]
    assert not emergency, [(datetime.fromtimestamp(r.start, NY), r.end - r.start) for r in emergency]
