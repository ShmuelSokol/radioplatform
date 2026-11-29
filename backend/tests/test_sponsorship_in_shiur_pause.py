"""Main's 9 PM time check pauses the Daf Yomi; Shmuel 2026-11-29 said yes to one
sponsorship in that pause before the shiur carries on. Station setting
`automation_config.sponsorships_in_shiur_pause` (0 = none, as before)."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.models.asset import Asset
from app.models.queue_entry import QueueEntry
from app.services.spot_schedule_service import Break, pause_room, plan_spots
from tests.test_make_up_today import NY, TODAY, _local, _spot, _station

# The Daf Yomi on air 8:00 to 9:00 and beyond (paused at 9:00 by the time check)
SHIUR = [(_local(20, 0), _local(21, 50))]


def _hard(h, m, places=3):
    return Break(_local(h, m), places, "hard", "TEST hourly", None, None)


def _soft(h, m, places=3):
    return Break(_local(h, m), places, "soft", "TEST quarter", None, None)


def _times(placed):
    return sorted(p.local.strftime("%H:%M") for p in placed)


def test_no_sponsorship_inside_a_shiur_unless_the_station_allows_it():
    spots = [_spot(f"s{i}", "late_evening") for i in range(3)]
    breaks = [_hard(21, 0), _soft(21, 15)]
    placed, unplaced = plan_spots(spots, NY, TODAY, 1, breaks=breaks, quiet=SHIUR)
    assert placed == [] and len(unplaced) == 3


def test_one_sponsorship_in_the_hard_break_that_pauses_the_shiur():
    spots = [_spot(f"s{i}", "late_evening") for i in range(3)]
    breaks = [_hard(21, 0), _soft(21, 15)]
    placed, unplaced = plan_spots(spots, NY, TODAY, 1, breaks=breaks, quiet=SHIUR, room_in_pause=1)
    assert _times(placed) == ["21:00"]  # one only, never the soft 9:15 inside it
    assert len(unplaced) == 2


def test_the_pause_is_used_only_when_other_breaks_are_as_full():
    spots = [_spot("a", "late_evening")]
    breaks = [_hard(21, 0), _hard(22, 0)]
    placed, _ = plan_spots(spots, NY, TODAY, 1, breaks=breaks, quiet=SHIUR, room_in_pause=1)
    assert _times(placed) == ["22:00"]


def test_pause_room_reads_the_station_setting():
    assert pause_room(SimpleNamespace(automation_config={})) == 0
    assert pause_room(SimpleNamespace(automation_config={"sponsorships_in_shiur_pause": 1})) == 1
    assert pause_room(SimpleNamespace(automation_config={"sponsorships_in_shiur_pause": "x"})) == 0


@pytest.mark.asyncio
async def test_the_last_check_lets_one_through_in_a_hard_pause(db_session):
    from app.services.program_block_service import _SponsorGuard

    st = await _station(db_session)
    st.automation_config = {"sponsorships_in_shiur_pause": 1}
    daf = Asset(id=uuid.uuid4(), title="TEST Daf Yomi", file_path="d.mp3", duration=3600.0, asset_type="shiur")
    a = Asset(id=uuid.uuid4(), title="TEST a", file_path="a.mp3", duration=20.0, asset_type="spot")
    b = Asset(id=uuid.uuid4(), title="TEST b", file_path="b.mp3", duration=20.0, asset_type="spot")
    db_session.add_all([daf, a, b])
    await db_session.flush()
    db_session.add(QueueEntry(id=uuid.uuid4(), station_id=st.id, asset_id=daf.id, position=1, status="pending",
                              source="block", preempt_at=_local(20, 30).astimezone(UTC)))
    await db_session.commit()
    guard = await _SponsorGuard.load(db_session, st, _local(20, 0).astimezone(UTC))
    nine = _local(21, 0)
    assert not guard.allows(a.id, _local(21, 15), "soft")  # a soft break inside: never
    assert guard.allows(a.id, nine, "hard")
    guard.took(a.id, nine)
    assert not guard.allows(b.id, nine, "hard")  # the pause holds one
    assert guard.allows(b.id, datetime(TODAY.year, TODAY.month, TODAY.day, 22, 0, tzinfo=NY), "hard")
