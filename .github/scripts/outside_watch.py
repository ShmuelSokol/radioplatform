"""Outside watch: a backstop that checks the station from GitHub, off every Kol B'ramah machine.

Runs every 5 minutes from .github/workflows/outside-watch.yml. It covers what the
in-backend air watch cannot report (the backend itself down) and what the PC watcher
misses while the PC is off, asleep or at the login screen.

Checks (each a separate line in the alert):
- the website (kbrlive.com) answers 200;
- api.kbrlive.com/health answers 200 (it runs SELECT 1 on the database, so a database
  that does not answer shows here as 503 or a timeout);
- the station list answers 200 with stations (a real read through the backend's pool;
  a full pool answers /health late or not at all, 2026-11-29);
- GET /playout-status answers 200 with JSON;
- every engine station is not on emergency music (`on_emergency`), and every station the
  site plays from the stream server (mode "server") has an engine that answers and a
  stream that sends audio.
A failure is checked again 30 s later before it counts.

2026-11-29 9:47 AM to 3:32 PM ET: the database stopped answering and both stations played
emergency music. This watch opened its issue and pushed at 9:46 AM, then every 30 min,
but every run stayed green, so the Actions list read as "passing". A run that pushes now
fails (red), at most twice an hour.

GitHub's schedule keeps no state, so an open issue titled TITLE remembers "failing":
first failure opens it and pushes ntfy, a reminder push at most every 30 minutes
(a comment on the issue marks it), and recovery closes it with one "OK again" push.

Env: NTFY_TOPIC (repo secret; never print it), GITHUB_TOKEN, GITHUB_REPOSITORY.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.environ.get("KBR_API", "https://api.kbrlive.com")
SITE = os.environ.get("KBR_SITE", "https://kbrlive.com")
STREAM_BASE = os.environ.get("KBR_STREAM_BASE", "https://stream.kbrlive.com/live")
TITLE = "Outside watch: the station is failing a check"
REMIND_EVERY = timedelta(minutes=30)
RECHECK_AFTER_SECONDS = 30
MIN_STREAM_BYTES = 16_000  # about 1 s of 128 kbps audio
UA = {"User-Agent": "kbr-outside-watch"}


def get(url, timeout=10.0, limit=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, (r.read(limit) if limit else r.read())


def stream_bytes(url, seconds=6.0):
    """Bytes the stream sent within `seconds` (0 when it does not answer)."""
    got = 0
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            end = time.monotonic() + seconds
            while time.monotonic() < end and got < MIN_STREAM_BYTES:
                chunk = r.read(4096)
                if not chunk:
                    break
                got += len(chunk)
    except Exception:
        pass
    return got


def _why(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"answered {e.code}"
    return f"does not answer ({type(e).__name__})"


def station_names():
    """{id: name} from the station list, and a problem line when the list fails."""
    try:
        status, body = get(f"{API}/api/v1/stations?limit=100", timeout=15)
        data = json.loads(body)
        rows = data.get("stations", data) if isinstance(data, dict) else data
        names = {str(s["id"]): s.get("name") or str(s["id"]) for s in rows}
    except Exception as e:
        return {}, f"station list {_why(e)}"
    if not names:
        return {}, "station list answered with no stations"
    return names, None


def problems():
    found = []
    try:
        status, _ = get(SITE, timeout=15, limit=2048)
        if status != 200:
            found.append(f"website {SITE} answered {status}")
    except Exception as e:
        found.append(f"website {SITE} {_why(e)}")
    try:
        status, _ = get(f"{API}/health")
        if status != 200:
            found.append(f"backend /health answered {status}")
    except Exception as e:
        # the backend or its database is down: the rest would only repeat it
        return found + [f"backend /health {_why(e)} (backend or database down)"]
    names, bad = station_names()
    if bad:
        found.append(bad)
    try:
        _, body = get(f"{API}/api/v1/playout-status", timeout=15)
        stations = json.loads(body).get("stations", {})
    except Exception as e:
        return found + [f"/playout-status {_why(e)}"]
    for sid, st in sorted(stations.items()):
        name = names.get(sid, sid)
        if st.get("on_emergency"):
            found.append(f"{name}: on emergency music")
        if st.get("mode") != "server":
            continue
        if not st.get("engine_ok"):
            found.append(f"{name}: the playout engine does not answer")
        got = stream_bytes(f"{STREAM_BASE}-{sid}")
        if got < MIN_STREAM_BYTES:
            found.append(f"{name}: the stream sent {got} bytes in 6 s (no audio)")
    return found


def gh(method, path, data=None):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={**UA, "Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"null")


def open_issue():
    for issue in gh("GET", "/issues?state=open&creator=github-actions%5Bbot%5D&per_page=50") or []:
        if issue.get("title") == TITLE and "pull_request" not in issue:
            return issue
    return None


def push(title, text, priority="high"):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print("NTFY_TOPIC is not set; no push sent")
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}", data=text.encode(), method="POST",
        headers={**UA, "Title": title, "Priority": priority, "Tags": "radio"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        print(f"ntfy push failed ({type(e).__name__})")


def main(sleep=time.sleep):
    """0 = all well or failing without a push this run; 1 = this run pushed a problem
    (the workflow turns that into a red run)."""
    found = problems()
    if found:
        sleep(RECHECK_AFTER_SECONDS)
        found = problems()
    now = datetime.now(timezone.utc)
    try:
        issue = open_issue()
    except Exception as e:  # GitHub not answering must not stop the push
        print(f"issue lookup failed ({type(e).__name__})")
        issue = None
    text = "\n".join(f"- {p}" for p in found)
    if found:
        print("FAILING\n" + text)
        for p in found:
            print(f"::error title=Outside watch::{p}")
        if issue is None:
            gh("POST", "/issues", {"title": TITLE, "body": f"First seen {now:%Y-%m-%d %H:%M} UTC\n\n{text}"})
            push("KBR outside watch: problem", text)
            return 1
        last = datetime.fromisoformat(issue["updated_at"].replace("Z", "+00:00"))
        if now - last >= REMIND_EVERY:
            gh("POST", f"/issues/{issue['number']}/comments",
               {"body": f"Still failing at {now:%H:%M} UTC\n\n{text}"})
            push("KBR outside watch: still failing", text)
            return 1
        return 0
    print("OK")
    if issue is not None:
        gh("POST", f"/issues/{issue['number']}/comments", {"body": f"OK again at {now:%H:%M} UTC"})
        gh("PATCH", f"/issues/{issue['number']}", {"state": "closed"})
        push("KBR outside watch: OK again", "Backend and streams answer again.", priority="default")
    return 0


if __name__ == "__main__":
    sys.exit(main())
