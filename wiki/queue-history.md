# Queue history clean-up

`queue_entries` keeps every row ever queued; what aired is in `play_logs`. On 2026-12-01 production had 1,025,701 rows, 1,863 waiting. 757,222 were made on 2026-11-20 (the engine asking for the next item every second during the first Shabbos, fixed by PR 483), marked played, never started. The table and its indexes no longer fit in the database's memory (224 MB shared buffers), and the rewrites of the waiting rows at every song change were the whole slow-query log (1.4 to 2.8 s).

`services/queue_history.py`, once a day when `QUEUE_HISTORY_KEEP_DAYS` > 0 (**0 = off, the default: removing production rows is Shmuel's decision**):
- finished rows (played, skipped, cancelled) made, started and due before the kept days go (never fewer than 7 days kept);
- rows marked played with no `started_at` go after 2 days;
- waiting and on-air rows are never touched; `play_logs` is never touched;
- 2,000 rows a statement with 1 s between; after 50,000 or more, `VACUUM (ANALYZE)` and `REINDEX TABLE CONCURRENTLY` (indexes 87 MB to 13 MB on a copy the size of production; 890,648 rows in 11 s locally).

While off it logs once a day how many rows it would remove.

Who reads finished queue rows: Sponsor panel and Sponsors tab (today), station-ID spacing and stale timed items (hours), block rotation (current). Missed plays use `play_logs`.

The tidy step (VACUUM, REINDEX CONCURRENTLY) runs when one run removed 50,000 rows or more, or when the table's indexes are over 300 bytes a row (and over 20 MB): a backend restart in the middle of the first big clean-up leaves the last run with few rows, and the indexes would have stayed as large as before (seen 2026-12-01, three deploys during the clean-up).

Known leftover (2026-12-01, production): about 14,700 rows "Silence (5 min)", status played, never started, created February to November, whose planned time is a coming blackout (15 distinct times up to 2027-03-12). The rule keeps them because their time has not passed. Harmless at this size and left alone on purpose: they sit on real Shabbos and Yom Tov times. Whoever next works on blackout fill should settle why played silence rows carry future times before any rule takes them.
