"""The outside watch (.github/scripts/outside_watch.py) alerts on every kind of outage.

2026-11-29 9:47 AM to 3:32 PM ET: the database stopped answering, both stations played
emergency music, and every watch run was green. Each case below must make the watch
report a problem, push once and fail its run; a healthy station must not."""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "outside_watch.py"
MAIN, JERU = "11111111-0000-4000-8000-000000000001", "22222222-0000-4000-8000-000000000002"


def _load():
    spec = importlib.util.spec_from_file_location("outside_watch", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _http_error(url, code):
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(b""))


def _healthy():
    stations = {"stations": [{"id": MAIN, "name": "Kol B'ramah Main"}, {"id": JERU, "name": "KBR Jerusalem"}]}
    status = {"stations": {
        MAIN: {"mode": "server", "engine": True, "engine_ok": True, "in_sync": True, "on_emergency": False},
        JERU: {"mode": "server", "engine": True, "engine_ok": True, "in_sync": True, "on_emergency": False},
    }}
    return {"site": (200, b"<html>"), "/health": (200, b'{"status":"ok"}'),
            "/api/v1/stations": (200, json.dumps(stations).encode()),
            "/api/v1/playout-status": (200, json.dumps(status).encode())}


@pytest.fixture
def watch(monkeypatch):
    mod = _load()
    answers = _healthy()
    sent = {"pushes": [], "issues": []}

    def get(url, timeout=10.0, limit=None):
        key = "site" if url.rstrip("/") == mod.SITE else next(k for k in answers if k != "site" and k in url)
        got = answers[key]
        if isinstance(got, Exception):
            raise got
        if isinstance(got, int):
            raise _http_error(url, got)
        return got

    def gh(method, path, data=None):
        if method == "GET":
            return []
        sent["issues"].append((method, path, data))
        return {"number": 7} if path == "/issues" else {}

    monkeypatch.setattr(mod, "get", get)
    monkeypatch.setattr(mod, "stream_bytes", lambda url, seconds=6.0: 64_000)
    monkeypatch.setattr(mod, "gh", gh)
    monkeypatch.setattr(mod, "push", lambda title, text, priority="high", topic=None:
                        sent["pushes"].append((title, text, topic)))
    return mod, answers, sent


def _run(mod, sent):
    code = mod.main(sleep=lambda s: None)
    return code, sent["pushes"]


def test_a_healthy_station_passes(watch):
    mod, _, sent = watch
    assert mod.problems() == []
    code, pushes = _run(mod, sent)
    assert code == 0 and pushes == []


def test_emergency_music_trips_the_watch(watch):
    mod, answers, sent = watch
    status = json.loads(answers["/api/v1/playout-status"][1])
    status["stations"][JERU]["on_emergency"] = True
    answers["/api/v1/playout-status"] = (200, json.dumps(status).encode())
    assert mod.problems() == ["KBR Jerusalem: on emergency music"]
    code, pushes = _run(mod, sent)
    assert code == 1 and len(pushes) == 1 and "emergency music" in pushes[0][1]


@pytest.mark.parametrize("answer, words", [
    (503, "backend /health answered 503 (backend or database down)"),
    (TimeoutError(), "backend /health does not answer (TimeoutError) (backend or database down)"),
])
def test_bad_database_health_trips_the_watch(watch, answer, words):
    """The 11-29 case: Supabase stopped answering, /health (SELECT 1) timed out or 503."""
    mod, answers, sent = watch
    answers["/health"] = answer
    assert mod.problems() == [words]
    code, pushes = _run(mod, sent)
    assert code == 1 and len(pushes) == 1


@pytest.mark.parametrize("answer, words", [
    (500, "/playout-status answered 500"),
    (522, "/playout-status answered 522"),
    (TimeoutError(), "/playout-status does not answer (TimeoutError)"),
])
def test_playout_status_down_or_erroring_trips_the_watch(watch, answer, words):
    mod, answers, sent = watch
    answers["/api/v1/playout-status"] = answer
    assert mod.problems() == [words]
    code, pushes = _run(mod, sent)
    assert code == 1 and len(pushes) == 1


@pytest.mark.parametrize("answer, words", [
    (500, "station list answered 500"),
    ((200, b'{"stations": []}'), "station list answered with no stations"),
])
def test_api_erroring_behind_a_healthy_health_check_trips_the_watch(watch, answer, words):
    """A full database pool: /health may still answer while real reads fail."""
    mod, answers, sent = watch
    answers["/api/v1/stations"] = answer
    assert words in mod.problems()
    code, pushes = _run(mod, sent)
    assert code == 1 and len(pushes) == 1


def test_website_down_trips_the_watch(watch):
    mod, answers, sent = watch
    answers["site"] = 522
    assert mod.problems() == [f"website {mod.SITE} answered 522"]
    code, pushes = _run(mod, sent)
    assert code == 1 and len(pushes) == 1


def test_engine_and_stream_checks_still_trip(watch, monkeypatch):
    mod, answers, sent = watch
    status = json.loads(answers["/api/v1/playout-status"][1])
    status["stations"][MAIN]["engine_ok"] = False
    answers["/api/v1/playout-status"] = (200, json.dumps(status).encode())
    monkeypatch.setattr(mod, "stream_bytes", lambda url, seconds=6.0: 0 if JERU in url else 64_000)
    assert mod.problems() == ["Kol B'ramah Main: the playout engine does not answer",
                              "KBR Jerusalem: the stream sent 0 bytes in 6 s (no audio)"]


def test_a_problem_that_clears_on_the_recheck_does_not_push(watch):
    mod, answers, sent = watch
    calls = {"n": 0}
    real = mod.problems

    def flaky():
        calls["n"] += 1
        return ["blip"] if calls["n"] == 1 else real()
    mod.problems = flaky
    code, pushes = _run(mod, sent)
    assert code == 0 and pushes == []


def test_still_failing_between_reminders_does_not_push_again(watch):
    from datetime import datetime, timezone
    mod, answers, sent = watch
    answers["/health"] = 503
    now = datetime.now(timezone.utc).isoformat()
    mod.gh = lambda method, path, data=None: (
        [{"title": mod.TITLE, "number": 7, "updated_at": now}] if method == "GET" else {})
    code, pushes = _run(mod, sent)
    assert code == 0 and pushes == []


def test_the_drill_fires_every_step_on_a_test_topic(watch, monkeypatch):
    """A manual drill run on a healthy station: red run, issue opened and closed, two
    pushes, all on a test topic and never on Shmuel's."""
    mod, _, sent = watch
    monkeypatch.setenv("NTFY_TOPIC", "real-topic")
    monkeypatch.delenv("NTFY_TEST_TOPIC", raising=False)
    code = mod.drill("KBR Jerusalem", sleep=lambda s: None)
    assert code == 1
    titles = [t for t, _, _ in sent["pushes"]]
    assert len(titles) == 2 and all(t.startswith("TEST drill") for t in titles)
    assert "KBR Jerusalem: on emergency music" in sent["pushes"][0][1]
    topics = {topic for _, _, topic in sent["pushes"]}
    assert len(topics) == 1 and topics != {None} and "real-topic" not in topics
    opened = [d for m, p, d in sent["issues"] if m == "POST" and p == "/issues"]
    assert opened and opened[0]["title"] == mod.DRILL_TITLE != mod.TITLE
    assert ("PATCH", "/issues/7", {"state": "closed"}) in sent["issues"]
    assert mod.problems() == []  # the fake stays inside the drill


def test_the_drill_uses_the_test_topic_secret(watch, monkeypatch):
    mod, _, sent = watch
    monkeypatch.setenv("NTFY_TEST_TOPIC", "test-topic")
    assert mod.drill(JERU, sleep=lambda s: None) == 1
    assert {topic for _, _, topic in sent["pushes"]} == {"test-topic"}


def test_a_drill_on_an_unknown_station_says_so(watch):
    mod, _, sent = watch
    assert mod.drill("No Such Station", sleep=lambda s: None) == 2
