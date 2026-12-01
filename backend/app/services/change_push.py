"""Tells every open tab that something was changed, so no screen needs a reload.

A person changing a playlist on a phone left the same page on a desktop showing the
old list: lists are kept a minute, pages already open never asked again, and the
control room's queue only on its 10 s poll. After every change a signed-in person
makes (the same calls the activity log records), each open tab hears a small nudge on
the socket it keeps open anyway (`/ws/site`), and asks again for the lists it is
showing that the change touches (`frontend/src/lib/liveRefresh.ts`).

The nudge names an area ("queue", "schedules"), the station when the address has
one, and the request id, so the tab that made the change (it already shows the
result) can pass it over. It carries no data: the socket is open to listeners too.
Several changes to one area within NUDGE_DELAY go out as one nudge.
"""
import asyncio
import json
import logging
import re

logger = logging.getLogger(__name__)

# After the answer, so the change is committed before any tab asks again, and a
# burst (drag a row five places) is one nudge.
NUDGE_DELAY = 0.15

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# Under /stations/{id}/ the next word names the area; these belong to the queue
_STATION_AREAS = {
    "queue": "queue", "controls": "queue", "play": "queue", "pause": "queue", "stop": "queue",
    "play-now": "queue", "enqueue": "queue",
}

# Calls sent as a change that change nothing (try the wording, draft an email)
_CHANGES_NOTHING = {"copy-review", "draft", "check"}

# (area, station) -> request ids waiting to go out
_waiting: dict[tuple[str, str | None], list[str]] = {}
_tasks: set[asyncio.Task] = set()


def area_of(sub_path: str) -> tuple[str, str | None] | None:
    """("queue", "<station id>") for "/stations/<id>/queue/skip"; ("schedules", None)
    for "/schedules/<id>/blocks". None when the address names nothing."""
    parts = [p for p in sub_path.split("/") if p]
    if not parts:
        return None
    if parts[0] == "stations":
        station = parts[1] if len(parts) > 1 and _UUID.match(parts[1]) else None
        if station and len(parts) > 2:
            return _STATION_AREAS.get(parts[2], parts[2]), station
        return "stations", station
    return parts[0], None


def nudge(sub_path: str, request_id: str | None = None) -> None:
    """A change was made at this address (after /api/v1): tell the open tabs soon."""
    where = area_of(sub_path)
    if where is None:
        return
    last = sub_path.rstrip("/").rsplit("/", 1)[-1]
    if "preview" in last or last in _CHANGES_NOTHING:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    ids = _waiting.get(where)
    if ids is not None:
        if request_id:
            ids.append(request_id)
        return
    _waiting[where] = [request_id] if request_id else []
    task = loop.create_task(_send_later(where))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _send_later(where: tuple[str, str | None]) -> None:
    try:
        await asyncio.sleep(NUDGE_DELAY)
        ids = _waiting.pop(where, [])
        from app.api.v1 import site_release

        if not site_release._tabs:
            return
        area, station = where
        await site_release._send_all(json.dumps({
            "type": "changed",
            "data": {"area": area, "station": station, "rids": ids[-20:]},
        }))
    except Exception as e:
        _waiting.pop(where, None)
        logger.warning("Could not tell open tabs about a change to %s: %s", where[0], e)
