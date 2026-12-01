# Wiki index

One concept per file. Lazy-loaded — Claude greps `log.md` first, then reads only relevant pages.

## Pages

- [streaming-architecture](streaming-architecture.md) — The playout engine (Liquidsoap + Icecast): pull next / report started, flags, server setup, outage behaviour
- [bug-reports](bug-reports.md) — 🐞 Report a bug: what a report carries, private GitHub copy, hourly Claude triage, ntfy push
- [audio-engine](audio-engine.md) — Client-side dual-deck Web Audio engine, crossfade, pre-loading, gap fixes
- [hourly-slots](hourly-slots.md) — Station ID, time announcements, weather, ad slots at :00/:15/:30/:45
- [admin-page-layout](admin-page-layout.md) — Full-width rule for every admin page, the padding the dark pages depend on, phone tables, the layout audit script
- [qnet-site-theme](qnet-site-theme.md) — The KBR Studio look on every admin and sponsor page: one shared skin (`.qn-site`), the generated colour remap, how to write a page under it
- [control-room](control-room.md) — Operator screen layout, liveControl.ts seam, insert-by-entry-id, where instant buttons are stored
- [station-modes](station-modes.md) — HS (hard start) and Spots mode switches, Panic, Errors pane: what they do and their limits
- [databank](databank.md) — KBR Studio's database window: songs/jingles/spots/blocks tables, spot end dates (on the schedules), day log to the millisecond
- [garbled-hebrew](garbled-hebrew.md) — Hebrew tags read as Latin-1 ("àìéäå äðáéà"): put right on every save of a title, artist or album; the rule that never touches real Latin text
- [dashboard-timing](dashboard-timing.md) — Elapsed timer overflow fix, WS vs REST data sources
- [skip-latency](skip-latency.md) — Instant skip rule: now-playing changes must WS-broadcast
- [station-rules](station-rules.md) — Which schedule rules apply to a station (its own, else the global ones) and the one function every check must read them through
- [lint-workflow](lint-workflow.md) — Wiki housekeeping procedure
- [release-pickup](release-pickup.md) — open tabs reload themselves onto a new release, never while audio plays
- [live-refresh](live-refresh.md) — every open tab refetches what someone else's change touched; no reloads
- [queue-history](queue-history.md) — clean-up of old finished queue rows (off until QUEUE_HISTORY_KEEP_DAYS is set)
- [listener-player-bar](listener-player-bar.md) — the station keeps playing on the other listener pages: the Listen page stays mounted, hidden; bar with Stop
- [live-listeners](live-listeners.md): when a listener counts as live, instant join/leave push to admin pages
- [playlist-generation](playlist-generation.md) — queue generated ahead from sequences of song types, artist distance, longest-rested first
- [rds-feed](rds-feed.md) — RDS manager: PS, RadioText rotation, sponsor lines, encoder feeds and pickup log, Magic RDS setup
- [song-request-matching.md](song-request-matching.md) — how listener requests map to library assets; known nickname + recall bugs
- [spot-schedules](spot-schedules.md) — Sponsor spot scheduling by daypart, how clock slots get filled, legacy single-spot fallback, sponsor portal data sources
- [schedule-look-ahead](schedule-look-ahead.md) — Conflict look-ahead page, shared block resolver, tie-break order, blocks are station-local time (were UTC)
- [sponsorship-copy-review](sponsorship-copy-review.md) — LP station sponsorship (not advertising) wording rules as editable data, AI copy review, basic-check fallback
- [sponsor-accounts](sponsor-accounts.md) — Sponsors page as a client database: status and dates, spots by stage, contracts, as-run log, missed plays
- [spot-recordings](spot-recordings.md) — Record Spots page: script, wording check, audio (Shprach stub makes placeholder tones), listen, approve into the library
- [program-blocks](program-blocks.md) — Named blocks ("Weather Sponsors"): one event that queues a run of items at clock times, hard or soft; replaces the built-in hourly time and weather
- [song-categories](song-categories.md) — A song in several categories (main + "Also in"), mix-only categories (shabbos, motzei_shabbos), how holiday lists relate, Erev/Motzei Shabbos playlists, sun times without coordinates
- [holiday-music](holiday-music.md) — Holiday lists of songs and shiurim mixed in before and during each holiday at a rising rate, per station settings, Holiday Music page
- [daf-yomi-intro](daf-yomi-intro.md) — "Up next, today's daf" clip before each Daf Yomi shiur: calendar and words in infra/daf-yomi, clips made and placed by the PC job
- [operator-actions](operator-actions.md) — Next with a fade choice, fire-now, insert at a point, intro length, hard/soft timed items (`timing_mode`)
- [multi-station-load.md](multi-station-load.md) — load test for many stations and listeners; what it found
- [station-permissions.md](station-permissions.md) — who may operate which station; the protected (FM) station
- [view-only-screens.md](view-only-screens.md) — one rule (useMayChange / canChange) for hiding or disabling change controls a role may not use
- [back-navigation.md](back-navigation.md) — the "‹ Back to …" line on staff pages, how a page comes back as it was (scroll, filters, open panel, tapped row lit), useNavState, deleted pages skipped
- [client-ip](client-ip.md) — the one helper that says who is calling (rightmost non-internal X-Forwarded-For hop) for rate limits, listeners, activity log
- [sign-in-sessions](sign-in-sessions.md) — what signs a person out everywhere: the session number in every token, bumped by a new password or a changed role
- [before-go-live](before-go-live.md) — decisions to look at again before the station depends on the site
- [activity-log](activity-log.md) — who did what: every staff change with before/after, sign-ins, screens opened, listener sessions; how rows are captured
- [air-watch](air-watch.md) — on-air self-check: late or missing time checks, dead air, engine drift, skipped timed items; alerts and ntfy
- [emergency-alerts](emergency-alerts.md) — EAS: what the certified box does vs our override (engine alert lane, device API, line input on the FM box), the 47 CFR 11.45 tone guard, log page
- [local-fm-box](local-fm-box.md) — Feeding FM from the transmitter room: the engine on a local box with a relay that keeps it on air with no internet (plan + library on disk); stages and gaps
- [look-at-the-screen-tests](look-at-the-screen-tests.md) — the browser guard, the walk of every page and control on three stations, the station isolation sweep
- [blackout-window-generation](blackout-window-generation.md) — Shabbos/Yom Tov windows: the rule, and how regenerate corrects stored ones without touching hand edits
- [omer-count](omer-count.md) — Sefiras HaOmer on the hour after the time check, next day from shekia per station (days only, as the siddur), 49 clips, per-station setting
- [shabbos-ending](shabbos-ending.md) — last song before Shabbos back-timed to end at candle lighting, the shofar, then the silence (per-station setting)
- [station-simulator](station-simulator.md) — the real scheduling/playout decisions on a virtual clock with a fake engine: whole broadcast days in minutes, rules checked over the play log
- [engine-harness](engine-harness.md) — run the real Liquidsoap engine locally with tones and check what was heard and when
- [live-shows](live-shows.md) — how a live show goes on air without a broadcast server: mic relay, automation pause/resume, hard stop
- [deploys](deploys.md) — what a merge to main publishes: website only for frontend changes, backend only for backend changes; how to check and force
- [library-delete](library-delete.md) — why a library delete was slow (indexes, locks), the 503 busy answer, and the throttle for bulk clean-ups
