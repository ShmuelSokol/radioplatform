"""Open tabs hear about every change (app/services/change_push.py).

A playlist changed on a phone stayed as it was on a desktop until a reload. After a
signed-in person's change every tab on the site socket gets a nudge naming the area,
so it asks again for what it shows.
"""
import asyncio
import json

import pytest

from app.api.v1 import site_release
from app.services import change_push


def test_area_of_an_address():
    st = "95358e09-1111-2222-3333-444455556666"
    assert change_push.area_of(f"/stations/{st}/queue/skip") == ("queue", st)
    assert change_push.area_of(f"/stations/{st}/queue") == ("queue", st)
    assert change_push.area_of(f"/stations/{st}/controls/play") == ("queue", st)
    assert change_push.area_of(f"/stations/{st}") == ("stations", st)
    assert change_push.area_of("/stations") == ("stations", None)
    assert change_push.area_of("/schedules/abc/blocks") == ("schedules", None)
    assert change_push.area_of("/playlists/templates/x/slots") == ("playlists", None)
    assert change_push.area_of("/") is None


class _Tab:
    def __init__(self):
        self.sent = []
        self.ws = self

    async def send_text(self, text):
        self.sent.append(json.loads(text))


@pytest.fixture
def tab(monkeypatch):
    t = _Tab()
    monkeypatch.setattr(site_release, "_tabs", {1: t})
    monkeypatch.setattr(change_push, "NUDGE_DELAY", 0.02)
    change_push._waiting.clear()
    return t


@pytest.mark.asyncio
async def test_a_burst_is_one_nudge_with_every_request_id(tab):
    st = "95358e09-1111-2222-3333-444455556666"
    for rid in ("c1", "c2", "c3"):
        change_push.nudge(f"/stations/{st}/queue/move-up", rid)
    change_push.nudge("/schedules/x", "c4")
    await asyncio.sleep(0.1)
    assert tab.sent == [
        {"type": "changed", "data": {"area": "queue", "station": st, "rids": ["c1", "c2", "c3"]}},
        {"type": "changed", "data": {"area": "schedules", "station": None, "rids": ["c4"]}},
    ]
    # and the next change is told again
    change_push.nudge("/schedules/x", "c5")
    await asyncio.sleep(0.1)
    assert tab.sent[-1]["data"]["rids"] == ["c5"]


@pytest.mark.asyncio
async def test_a_preview_or_a_wording_check_is_no_change(tab):
    change_push.nudge("/holidays/preview", "c1")
    change_push.nudge("/sponsorship/copy-review", "c2")
    change_push.nudge("/assets/x/enhance-preview", "c3")
    change_push.nudge("/ai-emails/draft", "c4")
    await asyncio.sleep(0.1)
    assert tab.sent == []


@pytest.mark.asyncio
async def test_a_signed_in_change_reaches_the_tabs_and_a_refused_one_does_not(client, auth_headers, tab):
    made = await client.post("/api/v1/categories", json={"name": "Nudge test"},
                             headers={**auth_headers, "X-Request-ID": "cabc123"})
    assert made.status_code < 300, made.text
    await asyncio.sleep(0.1)
    assert tab.sent == [{"type": "changed", "data": {"area": "categories", "station": None, "rids": ["cabc123"]}}]

    tab.sent.clear()
    again = await client.post("/api/v1/categories", json={"name": "Nudge test"}, headers=auth_headers)
    assert again.status_code == 409
    read = await client.get("/api/v1/categories", headers=auth_headers)
    assert read.status_code == 200
    anonymous = await client.post("/api/v1/categories", json={"name": "No"})
    assert anonymous.status_code in (401, 403)
    await asyncio.sleep(0.1)
    assert tab.sent == []
