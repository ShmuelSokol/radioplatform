# Live refresh: nobody reloads to see someone else's change

**Rule:** after every change a signed-in person makes, every open tab asks again for the lists it shows that the change touches. No page needs a reload, and no list waits for its poll.

## How
- Backend `services/change_push.py`: `ActivityMiddleware` (the same calls the activity log records) calls `nudge(sub_path, request id)` after an answer under 400. The nudge goes to every tab on `/ws/site` 150 ms later as `{"type": "changed", "data": {"area", "station", "rids"}}`; changes to one area in that time are one nudge. Area = first word of the address, or the word after `/stations/{id}/` (`queue`). It carries no data (the socket is open to listeners). Previews and wording checks are not changes.
- Frontend `lib/liveRefresh.ts`: `TOUCHES` maps an area to the first word of the React Query keys it touches. Lists on screen are fetched again; others are marked old. A key that names another station (a UUID after the first word) is left alone.
- The tab that made the change passes the nudge over: `api/client.ts` notes the `X-Request-ID` of every change it sends and the nudge lists the ids. No new request header (a new header would need the backend's CORS list first; see known gotchas).
- While a field has the caret or a dialog is open (`personIsBusy`), nothing on screen is fetched again; it happens when the person is done. A form filled from a list must not jump under their hands.
- Tabs with no sign-in (listeners) wait up to 2 s at random.

## Adding a screen
A new list whose key's first word is not the area's own name needs a line in `TOUCHES`. An unknown area falls back to keys that start with the area's name.

## Not covered
Changes the server makes by itself (the scheduler topping up the queue, the engine starting an item) are not requests: the queue follows those by the now-playing socket and its 10 s poll.

## Test
`frontend/e2e/live-refresh.mjs` (two people on a real backend: 187 ms for a list, 182 ms for the control room queue, was up to 10 s or never), `backend/tests/test_change_push.py`.

The emergency banner (`components/layout/EmergencyBanner.tsx`) is pushed over the same socket; its safety poll is every 60 s while the socket is open and every 5 s while it is down, and runs in background windows too.
