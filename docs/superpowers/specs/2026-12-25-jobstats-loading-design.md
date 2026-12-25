# Jobstats page: faster loading

Date: 2026-12-25. Status: built, not committed; the owner questions at the
end are still open. See "As built" for what differs from the design. Base commit `1cbd373`, branch
`feature/jobstats-scatter` (worktree `Slurm-Monitoring-ts`). Line numbers are for that commit.
Scope: `/api/jobstats/jobs` in `jobstats_web.py` and `load()` / `reload()` in `static/jobstats.js`.

## Why

Opening `/jobstats` takes 4 s for the default 7 day view, about 10 s for 30 days, and 90 days
always fails. Reopening the page a few minutes later costs the same again.

## What is slow today (checked 2026-12-25)

Measured in a fresh Python process against the live slurmdbd, with the worktree's `jobstats_web.py`.

| Range | Rows | sacct text | sacct | parse | `build_row` | JSON | gzip 6 |
|---|---|---|---|---|---|---|---|
| 7 d | 37,209 | 10.2 MB | 2.2 s | 0.13 s | 0.71 s | 0.31 s | 0.37 s |
| 30 d | 93,593 | about 28 MB | 4.3 s | 0.4 s | 3.2 s | 0.8 s | 0.9 s |
| 90 d | 194,835 (81,595 with GPUs) | over the cap | fails | | | | |

The 30 d and 90 d sacct times and the 30 d split are from the coordinator's run the same day. The
90 d row count is from one slim sacct query (no `AdminComment`).

Causes, all in `explorer_rows()` (`jobstats_web.py:494`) and `load()` (`static/jobstats.js:270`):

1. The cache key is the minute-rounded `(from, to)` (`query_bounds`, line 489). The page sends
   `to = Date.now()` (`bounds()`, line 250). The key changes every minute, so an entry is never hit
   after the minute ends.
2. `CACHE_TTL_S = 60`. After that the whole range is fetched and decoded again.
3. The size estimate is `len(text) * 3`. For 30 d that is 83 MB, over `CACHE_BYTES` (64 MB), so
   30 d is served and never cached (line 507).
4. 90 d needs more than `SACCT_MAX_BYTES` (32 MB) or more than `SACCT_TIMEOUT_S` (10 s) in one call.
5. A second tab asking during a load gets 503 "busy". The page retries 3 times, 2 s apart. A 30 d
   load takes longer than that.
6. JSON and gzip are redone for every response: 0.7 s for 7 d, 1.7 s for 30 d, even on a cache hit.

The live service runs one gunicorn worker with 4 threads (`deploy/bcm11/run.sh:37`), so one
in-memory cache serves every request. Its RSS was 522 MB on 2026-12-25, 15 minutes after a start.

## Goals

- Reopening the page, or coming back to it, answers in under 1 s of server time for 7 d and 30 d
  when the store is warm.
- An old entry is brought up to date with a small sacct query, not a full one.
- 90 d works.
- Reload asks sacct again every time.
- Same response fields as today. Three fields are added.

## Non-goals

- A database, a file cache, or a new dependency. The store is in memory and is lost on restart.
- A background refresh thread or a timer.
- Browser-side caching (ETag, `sessionStorage`). The server answers fast enough once warm.
- Changing `aggregate()`, `group_key()`, the detail, time-series or compare routes.
- Making the first load after a restart faster. It costs one full query, as today.

## How finished rows change (measured)

The design rests on which rows can still change. Checked on live data, 2026-12-25:

| Change | When | Seen in the data |
|---|---|---|
| Running job: elapsed time, then end and final state | until it ends | 234 running rows in 7 d |
| New submission, pending job starts, pending job cancelled | any time | 15 pending, 467 never-started rows with an end time |
| Summary (`AdminComment`) written by the timer | 10 to 14 min after the end (`~/docs/jobstats/CONTEXT.md`, step 6) | rows that ended under 14 min ago were all `missing` |
| Summary written late | about 23 to 24 h after the end | of 551 `missing` rows in a snapshot, 155 were filled 48 min later. Most were the timer's. At least 21 had ended 23.3 to 24.0 h before. Only 1 GPU row older than 24 h was still `missing` |
| Requeue | any time | sacct (no `-D`) shows one record per job ID. 0 duplicate `jobid_raw` in 37,209 rows |
| Job appears late with an end in the past | slurmdbd catching up after an outage | not seen. sacct fails while slurmdbd is down, so the store's clock does not advance past the gap |
| Admin edit of an old job (`sacctmgr modify job`) | rare | not seen |

Finished rows that already had a summary did not change at all between two snapshots 48 minutes
apart (0 of about 36,000).

## Design

Two changes carry the speed-up: one row store that is updated in place, and rows kept as ready JSON.

### 1. The store

One store replaces the per-minute entries for windows that end now.

- `rows`: dict `jobid_raw -> entry`. One entry per job ID, as sacct returns it without `-D`.
- `from_s`: the store holds every job that overlaps `[from_s, now]`.
- `delta_at`: wall time just before the last sacct call that updated the store.
- `sweep_at`: the same for the last sweep (below).
- `span_s`: the widest range asked for. `wide_at`: when a range over 30 d was last asked for.
- `bytes`: running size estimate.

An entry holds the few fields the route needs to filter, count and sort (`end`, `start`, `submit`,
`jobid_raw`, `not_started`, `alloc_gpus`, `summary_state`) and `json`, the row as compact JSON bytes.
Suggested shape: a small `__slots__` class with `__getitem__`, so `filter_window()` and
`_sort_key()` work on it unchanged. The full row dict is not kept.

A request `[from, to]` uses the store when `to` is within `LIVE_SLACK_S` of now, or when
`from >= from_s` (a past window inside what is held). Any other window (a custom range that ends in
the past and starts before `from_s`) takes today's direct path and today's `_explorer_cache`, with
the same entry type and the corrected size estimate.

### 2. Keeping the store right

Each store request runs these steps under a refresh lock. Only one thread refreshes at a time.

1. **Delta.** Skipped if `now - delta_at < DELTA_TTL_S` and the request is not a Reload. Otherwise
   one call: `sacct -S (delta_at - DELTA_MARGIN_S) -E now+60`. sacct returns every job that was
   pending or running at any time in that window, so the answer contains every job that is open now
   and every job that ended since the look-back point. Merge rule:
   - each returned row replaces the entry with the same `jobid_raw`. This covers running to
     finished, new jobs, requeue (same ID, new submit time, so the row `key` changes) and summaries
     written in the last `DELTA_MARGIN_S`;
   - a stored entry with no end time that the delta did not return is removed. It can no longer be
     open, and it did not end in the window, so the record is gone.
   `DELTA_MARGIN_S` (20 min) is longer than the timer's 14 minutes, so a summary written on time is
   always picked up by the first delta after it lands.
2. **Sweep.** If `now - sweep_at >= SWEEP_EVERY_S`, or the request is a Reload, the delta reaches
   further back: to the oldest end time among finished entries whose summary is `missing` and that
   ended less than `SWEEP_MAX_S` ago. This picks up the summaries written about 24 h late. It is
   the same sacct call with an earlier `-S`, not a second call.
3. **Extend.** If `from < from_s`, load the missing part in chunks of `CHUNK_S`, newest first:
   `sacct -S lo -E hi` with `hi` starting at `from_s` (or now+60 for an empty store). After each
   chunk the rows are merged and `from_s` moves back to `lo`. A later answer always overwrites an
   earlier one. The delta runs before the chunks, so every chunk is newer than `delta_at`.
   (Changed after the review: a chunk never replaces an entry. See "As built".)
4. **Slide.** `from_s` moves up to `now - span_s - 1 day`, and entries that ended before `from_s`
   are dropped. If no request needed more than 30 d for `WIDE_IDLE_S`, `span_s` falls back to 30 d.

Checked on live data with a scratch prototype (not product code):

| Base snapshot age | Refresh | sacct | Rows returned | Rows that differ from a full 7 d query |
|---|---|---|---|---|
| 6 min | delta, 20 min margin | 0.07 s | 399 | 1 (late summary) |
| 6 min | sweep, 24.1 h back | 0.28 s | 5,382 | 0 |
| 55 min | delta, 20 min margin | 0.08 s | 801 | 22 (late summaries) |
| 55 min | sweep, 24.9 h back | 0.29 s | 5,607 | 0 |

The "remove open entries the delta did not return" rule removed 0 rows in all four runs. It is a
guard, not a common path.

What the store does not catch: a change to a job that ended more than `SWEEP_MAX_S` ago (an admin
edit, a summary written more than 36 h late, a slurmdbd repair). Those rows stay as first loaded
until the service restarts. See the owner questions.

A failure never leaves a half state. A failed delta changes nothing. A failed chunk keeps the chunks
already merged, because the store is complete for `[from_s, now]` after every chunk. A retry
continues from there.

### 3. Constants

| Name | Value | Reason |
|---|---|---|
| `LIVE_SLACK_S` | 300 | the page sends `to = Date.now()`; a tab left open sends a slightly old `to` |
| `DELTA_TTL_S` | 20 | two tabs or a quick reopen share one delta. Replaces the 60 s TTL for these windows |
| `DELTA_MARGIN_S` | 1200 | over the timer's 10 to 14 min |
| `SWEEP_EVERY_S` | 1800 | the late summaries are a day late already |
| `SWEEP_MAX_S` | 36 h | late summaries were seen up to 24.1 h after the end |
| `CHUNK_S` | 10 d | newest 10 d today: 48,203 rows, under 14 MB of text, against the 32 MB cap and 10 s timeout |
| `STORE_BYTES` | 384 MB | 90 d today is about 230 MB (below) |
| `STORE_ROW_OVERHEAD` | 400 | bytes per entry besides the JSON |
| `WIDE_IDLE_S` | 6 h | drop back to 30 d of rows after a 90 d look |
| `STALE_MAX_S` | 3600 | older than this, a failed refresh is an error, not stale data |
| `REFRESH_WAIT_S` | 30 | how long a second request waits for a load in progress |
| `JOBS_GZIP_LEVEL` | 4 (first built with 1) | see "Changes after the review" |

`SACCT_TIMEOUT_S`, `SACCT_MAX_BYTES`, `MAX_ROWS`, `MAX_SPAN_MS`, `CACHE_TTL_S`, `CACHE_ENTRIES` and
`CACHE_BYTES` keep their values. The last three now apply to the direct path only.

### 4. Memory

Measured with `tracemalloc` on the 7 d snapshot (37,209 rows):

| Form | Per row | 7 d | 30 d (93.6k) | 90 d (195k) |
|---|---|---|---|---|
| Row dicts, as cached today | 1,298 B | 48 MB | about 121 MB | about 253 MB |
| JSON bytes per row | 767 B mean (702 B median for CPU-only, 945 B for GPU rows) | 29 MB | 72 MB measured | about 150 MB |
| JSON bytes plus entry | about 1,170 B | 44 MB | about 110 MB | about 230 MB |

The prototype's peak RSS grew by 127 MB while loading 30 d, sacct text included.

The store counts `len(json) + STORE_ROW_OVERHEAD` per entry. If an extend step would pass
`STORE_BYTES`, it stops and the request fails with 503 `too_large`, as a too-large range does
today. The rows already held stay. The standing cost is about 110 MB for 30 d. A 90 d look adds
about 120 MB until `WIDE_IDLE_S` passes. The host has 327 GB available.

The direct path's size estimate changes from `len(text) * 3` to the same per-entry count.

### 5. Concurrency

- `_sacct_slot` stays: one sacct process at a time, shared with the detail and compare routes, and
  never waited for. Each chunk takes and frees the slot, so a detail request can run between chunks.
- `_cache_lock` stays a short lock around reads and merges of the dicts. It is not held during I/O.
- New `_refresh_lock`: held by the one thread that runs steps 1 to 4.
- A request that finds the lock taken:
  - if the store already covers its window, it waits up to 3 s, then answers from the store as it
    is, marked stale if `delta_at` is older than `DELTA_TTL_S`;
  - if not (two tabs opened on a cold service), it waits up to `REFRESH_WAIT_S` for the other
    load, then checks again. Usually the store now covers it and no second sacct runs. Only one
    request may wait like this. Any further one gets 503 busy with `Retry-After: 2`, as today. With
    4 threads this leaves at least 2 for the rest of the dashboard.
- If the delta cannot run (slot busy, sacct error or timeout) and the store covers the window and
  `delta_at` is under `STALE_MAX_S` old, the answer is 200 with `stale: true`. Otherwise it is the
  503 of today. A cold request that finds the slot busy still gets 503 at once
  (`test_busy_slot_returns_503_at_once` stays as written).
- A 90 d cold load is one long request (about 25 s). gunicorn's `--timeout 120` is a worker
  heartbeat under the threaded worker, not a request limit, and the other 3 threads keep serving.

### 6. Response: JSON and gzip

The route joins the stored JSON bytes of the selected rows and adds the envelope around them. No
row is serialized per request. Compression drops from level 6 to `JOBS_GZIP_LEVEL` for this route
only. `_json_response()` and the other routes are unchanged.

Measured on the prototype store (filter, sort, join, gzip):

| Response | Rows sent | JSON | Level 6 | Level 1 |
|---|---|---|---|---|
| 7 d, all jobs | 37,209 | 28.0 MB | 0.37 s, 2.2 MB | 0.15 s, 3.0 MB |
| 30 d, all jobs (capped at 60,000) | 60,000 | 45.3 MB | 0.79 s total, 3.7 MB | 0.42 s total, 5.4 MB |
| 30 d, GPU only | 31,801 | 28.0 MB | 0.54 s total, 2.9 MB | 0.26 s total, 4.0 MB |

For 7 d the filter, sort and join add about 0.08 s. Level 3 on 7 d: 0.17 s, 2.8 MB.

Expected server time when warm, delta included (0.1 s with its 400 to 800 rows): 7 d about 0.35 s,
30 d about 0.55 s, 90 d about 0.75 s. A request that also runs the sweep adds about 0.6 s (0.3 s
sacct, 0.3 s to decode about 5,500 rows), at most once per 30 minutes.

Cold loads, measured with 7 d chunks: 7 d 4.2 s, 30 d 13.1 s in five chunks. Each sacct call
costs at least 1.1 s, so 10 d chunks are used: 30 d in three calls should take about 10 s, as
today. 90 d is nine calls, estimated at 25 s. This is the first 90 d number that is not a 503.

`MAX_ROWS` is unchanged. A 90 d view of all jobs still shows the newest 60,000 of about 195,000
and says so. 90 d of GPU jobs is 81,595 rows, also capped.

### 7. Response fields

All current fields stay: `jobs`, `counts`, `window`, `truncated`, `total`, `gpu_only`,
`timeseries`, `generated_at`, `source`. Rows are byte-for-byte what `build_row()` gives today.

Added:

- `sacct_at` (epoch ms): when sacct last answered for these rows. For the store this is `delta_at`.
  Running jobs' `elapsed_s` and `gpu_hours` are as of this time.
- `stale` (bool): true when a refresh was due and could not run.
- `refresh`: `"none"`, `"delta"`, `"sweep"`, `"load"` or `"direct"`. For tests and the log.

New query parameter: `fresh=1`. It skips `DELTA_TTL_S` and forces the sweep. On the direct path
it skips the cache read. Any other value is ignored.

Each refresh logs one line: kind, sacct seconds, rows returned, store rows and bytes.

### 8. Page (`load()` and `reload()` only)

- `reload()` calls `load()` with a fresh flag. `load()` appends `&fresh=1` to the URL from
  `C.jobsQuery()` and keeps the flag across its 503 retries. Range changes and the first load do
  not send it.
- The label in `#js-updated` reads `sacct at HH:MM:SS` from `sacct_at`, or from `generated_at`
  when the field is absent. With `stale: true` it reads
  `sacct at HH:MM:SS (N min old, could not refresh)` and gets the existing `bad` style.
- While a request is out, the tables on screen stay up when the range is unchanged, as today. The
  message says `Loading jobs from sacct…`. For a range over 30 d it adds
  `The first load of a long range can take half a minute.`
- `cache: "no-store"` stays. The server store is the cache. A browser copy could show old rows
  with no age on them.
- `st.nowS` stays `generated_at / 1000`.

Coming back from a job page or a comparison already reuses `st.data` (`jobstats.js:1030`). Coming
back from another page of the dashboard is a new request and takes the warm path.

### 9. Restart and background work

- No warm-up at start. The first open after a restart is a full load (4 s for 7 d), as today.
  Importing the module still starts no subprocess (`test_import_runs_no_subprocess`).
- No periodic refresh. A delta costs slurmdbd 0.07 s and runs only when someone opens the page.
  After a night with no visitors the first delta covers the idle hours (12 h: 0.18 s, 2,934 rows).
  If `delta_at` is more than `CHUNK_S` old, the store is dropped and loaded again.
- The store assumes one worker process. With more workers each would hold its own copy.

## Tests

New file `tests/test_jobstats_cache.py`. It uses a fake `run_capped` that answers by `-S` / `-E`
and a patched clock. Test data is synthetic.

1. Two requests one minute apart with `to = now`: one full sacct call, then one delta call whose
   `-S` is `delta_at - DELTA_MARGIN_S`. Inside `DELTA_TTL_S`: no call.
2. Delta merge: a running row becomes finished; a new job appears; a `missing` summary becomes
   `ok`; a requeued job (same ID, new submit) replaces the old key; an open entry the delta does not
   return is removed.
3. Sweep: an entry that ended 23 h ago with a `missing` summary is fetched again once
   `SWEEP_EVERY_S` has passed, and at once with `fresh=1`. One that ended 40 h ago is not.
4. Extend: 7 d then 30 d loads only the older part, in `CHUNK_S` pieces. A row in two chunks
   appears once. A failed chunk gives 503, keeps the earlier chunks, and the retry starts at the
   failed one.
5. The response equals what the direct path gives for the same sacct text: same rows, order,
   `counts`, `total`, `truncated`, with and without `gpus=1`, and with `MAX_ROWS` patched low.
6. A past window inside the store makes no sacct call. A past window outside it takes the direct
   path.
7. Stale: slot busy with a warm store gives 200, `stale: true` and the old `sacct_at`. Past
   `STALE_MAX_S` it gives 503.
8. Two threads on a cold store: one sacct load, two 200 answers. A third waiter gets 503 busy.
9. `STORE_BYTES` patched low: the extend step stops with 503 `too_large` and the store keeps what
   it had. Slide drops entries that ended before `from_s`, and `span_s` falls back after
   `WIDE_IDLE_S`.
10. `clear_caches()` empties the store.

Edits to `tests/test_jobstats_web.py`: add `sacct_at`, `stale` and `refresh` to the expected key
set (`KEYS`, used by `test_default_unchanged` and the response shape test), and drop them where
bodies are compared across calls. The existing route tests use fixed windows in October 2026, so
they keep running on the direct path.

Behavior check before merge: for one 7 d and one 30 d window, fetch from the old code and the new
code a few seconds apart and compare the row sets. Only running rows may differ.

## Decisions

1. One in-memory store keyed by job ID, updated by a small sacct query, in place of full results
   keyed by minute.
2. Rows are kept as JSON bytes plus 7 small fields. This removes the per-request JSON cost and uses
   slightly less memory than the dicts cached today.
3. A finished row with a summary is treated as final. Late summaries are handled by the 20 minute
   margin and the 30 minute sweep, both sized from measured delays.
4. Reload means: delta and sweep now. It does not load the whole range again.
5. 90 d is loaded in 10 d chunks, newest first, each under the existing timeout and byte cap.
6. A busy or failing sacct gives the stored rows with their age, for up to one hour.
7. No warm-up, no background thread, no browser cache.
8. gzip level 1 for this route. Changed to 4 after the review.

## For the owner to decide

1. **Reload.** As designed it refreshes everything that is known to change (under 1 s). A job that
   ended over 36 h ago and is edited later stays as first loaded until the service restarts. The
   alternative is that Reload loads the whole range again: always exact, but 4 s for 7 d, 10 s
   for 30 d and 25 s for 90 d on every click, as today.
2. **Memory.** About 110 MB standing for 30 d, about 230 MB while 90 d is in use. Is that
   acceptable for the dashboard service on the headnode?
3. **90 d.** The first 90 d load takes about 25 s and nine sacct calls. Keep it, or cap the page
   at 30 d?
4. **gzip.** Settled at level 4 after the review. Level 1 saves 0.2 to 0.4 s of server time and adds 0.8 to 1.7 MB to the download.
   On a slow link level 6 is the better choice. Which link matters?
5. **Warm-up at start.** One 7 d query (2.2 s of slurmdbd time) per restart would make the first
   open fast too. Not included. It needs a start hook in `app.py`, outside this track.
6. **The late summaries.** Some jobs get their summary 23 to 24 h after they end, not after 14
   minutes. At one moment 482 finished rows under 36 h old had none yet. The design copes with it. Whether the writer should be looked at is a
   separate question.

## As built (2026-12-25)

Code: "the row store" section and `api_jobstats_jobs()` in `jobstats_web.py`, `load()` and `reload()`
in `static/jobstats.js`. Tests: `tests/test_jobstats_cache.py` (44).

### Differences from the design

1. **Open entries that a delta does not return** are looked up by job ID before they are removed
   (one more sacct call, `-j`). The design removed them at once. If slurmdbd catches up after an
   outage, a job can get an end time that is older than the delta reaches. The job would then have
   been missing until a restart. If the lookup fails, the entry stays, the answer is `stale`, and
   the next refresh tries again.
2. **A load reaches back `LIVE_SLACK_S` further than asked.** Without this, a browser clock that is
   a few minutes behind would cause a small extra sacct call.
3. **Chunks are equal parts of the missing range**, up to one hour longer than `CHUNK_S`. With
   fixed 10 d chunks, the end margin and item 2 would add a fourth call for 30 d.
4. **`BASE_SPAN_S` is 30 d plus 10 minutes.** The page's 30 d range is a few ms over 30 d when it
   arrives, and must not count as a wide look.
5. **A past window inside the store follows the same refresh rules** as a live one. It makes no
   sacct call within `DELTA_TTL_S`. After that it may, because the window can end after the last
   refresh.
6. **A waiting request looks at the store every 0.25 s.** A 7 d request made during a 90 d load is
   answered as soon as its 7 days are in.
7. **`unparsed` is counted per job ID**, so a line seen in two calls is not counted twice.
8. **Memory after a wide look** is freed by the first request after `WIDE_IDLE_S`. There is no timer. See
   "Changes after the review" for what the process gives back.
9. **The log line per refresh is at INFO.** gunicorn runs with the default level, so it does not
   show in the journal. A failed refresh logs a warning, which does.
10. **The stale label** uses the red text style of the time-series status, not the message box. Under
    one minute it reads `under 1 min old`. The text is now `could not refresh`, see below.

### Changes after the review

1. **Requeued jobs.** sacct has one record per run of a requeued job, all with the same ID. It shows the
   newest one that overlaps the queried window. A chunk that ends before the requeue therefore returns
   the old run. The design said that a later answer always overwrites an earlier one, and that was wrong
   for chunks. The rules are now:
   - a load chunk never replaces an entry. The entry came from a later window, so it is the same run or a
     newer one. This also holds when two runs have the same submit time;
   - a delta or sweep replaces an entry unless its record has an older submit time. An equal submit time
     replaces, because the window ends now;
   - an open entry that a delta answers only with an older run is looked up by ID, like one that does not
     come back. That answer covers all time and always counts.

   Right after a requeue, sacct can show the ended run (`REQUEUED`) until the next one is eligible. The
   store shows the same, and a later delta brings the new run.
   One difference from a direct query stays. The store holds one record per ID, so a past window inside the
   store does not show an earlier run of a job that was requeued later.
2. **Busy answers.** `Retry-After` on a 503 means another request is using sacct. The page then asks again
   every 2 s for up to 90 s (`BUSY_WAIT_MS`) and shows
   `Another request is using sacct. Waiting for it (12 s so far)…`. After that it stops and says so. A 503
   without `Retry-After` means sacct failed. It is retried 3 times, as before, and the message names the
   reason. The server still lets one request wait, so a load holds at most 2 of the 4 threads.
3. **gzip level 4.** CPU time and size, median of 12 runs on two saved answers:

   | Level | 28.1 MB answer | 28.0 MB answer, 30 d |
   |---|---|---|
   | 1 | 0.110 s, 3.42 MB | 0.114 s, 4.03 MB |
   | 3 | 0.120 s, 3.01 MB | 0.131 s, 3.58 MB |
   | 4 | 0.168 s, 2.76 MB | 0.187 s, 3.32 MB |
   | 5 | 0.195 s, 2.51 MB | 0.220 s, 3.04 MB |
   | 6 | 0.259 s, 2.36 MB | 0.303 s, 2.87 MB |

   With the download time added, levels 3 to 6 are within 0.4 s of each other at 10 Mbit/s and within
   0.2 s at 100 Mbit/s. No level is clearly better than 4. The link is calculated, not measured over the VPN.
4. **Memory.** glibc keeps freed rows, so the RSS did not fall when the store did. `_slide()` now calls
   `malloc_trim(0)` after it drops 20,000 rows or more (`TRIM_ROWS`), outside `_cache_lock`. On a system
   without glibc it does nothing. Measured with 194,000 made-up rows:

   | | RSS without trim | RSS with trim |
   |---|---|---|
   | after 7 d | 199 MB | 199 MB |
   | after 90 d | 439 MB | 439 MB |
   | 7 h later, store back to 31 d | 399 MB | 300 MB |
   | after five more days of 7 d requests | 399 MB | 353 MB |

   The call took 6 ms. The rest is memory that Python and glibc keep for reuse.
5. **A store emptied while a request waits** no longer gives a 500. The request waits for the load like
   any cold request.
6. **The stale label** reads `(N min old, could not refresh)`. sacct may have failed for another reason
   than being busy. A failed refresh logs its reason.

7. **The sacct time follows the rows.** `render()` writes the label and `clearTables()` empties it. After a
   failed switch to another range the header no longer shows the time of the old range. `reload()` calls
   `render()` before `load()`, so a range still in memory shows its rows and time during the refresh.

Checked on live data: a 7.3 d range, then widened to 9 d. The extra chunk returned 108 IDs that the store
already had. 34 of them came back as an older, `REQUEUED` run, and all 34 kept their current run. After a
delta and a Reload, all 46,158 rows equaled one full 9 d query, apart from `elapsed_s` and `gpu_hours`.

Checked in a browser with a made-up sacct that takes 3 s per call: two requests held a cold 90 d load, and
the page was the third. It showed the waiting message, got 13 busy answers and then its rows.

### Measured

These numbers are from the first build, with gzip level 1 and no trim. Private gunicorn copies on the headnode with the flags of `deploy/bcm11/run.sh`, one after the
other. Times are for the whole request on loopback, gzip included.

| Request | Base `1cbd373` | Row store |
|---|---|---|
| 7 d, first | 4.34 s | 4.59 s |
| 7 d, repeat at once | 0.81 s | 0.34 s |
| 7 d, after 62 s | 4.25 s | 0.39 s |
| 7 d, Reload | 4.3 s after a minute | 0.79 s |
| 30 d, first | 9.62 s | 9.10 s with 7 d held; 12.7 s from empty |
| 30 d, repeat at once | 9.19 s | 0.59 s |
| 30 d, after 62 s | not cached, as above | 0.66 s |
| 30 d, Reload | not cached, as above | 0.93 s |
| 90 d, first | 503 `too_large` after 7.7 s | 22.2 s with 7 d held |
| 90 d, repeat after the load | 503 | 0.85 s |
| Download, 7 d and 30 d | 2.37 MB, 3.73 MB | 3.43 MB, 5.39 MB |

The 12.7 s is one run in a plain Python process, not through gunicorn.

RSS of the worker: base 148 MB after the first 7 d and 275 MB after 30 d. Row store 139 MB after
7 d, 221 MB after 30 d, 336 MB after the 90 d load and 397 MB after five more requests. The store counted
109 MB for 93,634 rows (30 d).

Three 7 d requests 0.3 s apart on a cold service: two answers from one load (4.9 s and 4.6 s) and
one 503 busy. A 7 d request 5 s into a 90 d load took 0.38 s.

### Checked against full queries

One store, loaded once and then only refreshed. Each answer was compared, field by field, with one
full sacct query over the same window, decoded by the base commit's code.

| Minutes after the load | Range | Refresh | Rows | Finished rows that differ |
|---|---|---|---|---|
| 2 | 7 d | delta | 37,174 | 0 |
| 2 | 30 d | none | 93,634 | 0 |
| 15 | 7 d | delta | 37,197 | 7 |
| 28 | 7 d | delta | 37,168 | 10 |
| 50 | 30 d | delta (sweep held back) | 93,766 | 17 |
| 50 | 30 d | sweep (`fresh=1`) | 93,766 | 0 |
| 50 | 7 d | none | 37,148 | 0 |

- All 7, 10 and 17 rows are the known late summaries: `missing` became `none`, 24.1 to 24.9 h
  after the end. The sweep fixed all of them. In normal use a request sweeps when the last sweep is
  30 minutes old.
- Running rows differed only in `elapsed_s` and `gpu_hours` (0 to 231 rows, the seconds between the
  two calls).
- The 15 minute full query had one more row: a job submitted after the first answer.
