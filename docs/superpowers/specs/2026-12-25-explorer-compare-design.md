# Explorer Compare: SM activity over time for 2 to 4 jobs (jobstats phase C, part 3)

Date: 2026-12-25. Status: approved by Aram on 2026-12-25 (stacked charts
confirmed), then corrected after a Fable 5.2 builder check. Base commit `a46cbef`; line numbers below
are for that commit. Work happens on `feature/jobstats-scatter` (worktree `Slurm-Monitoring-ts`), then
fast-forwards into `bcm11-jobstats`.
Visual reference: `/home/adovlatyan/images/jobstats-scatter-and-compare_20261118_144745.png`, lower half.
Builds on `2026-11-18-job-timeseries-design.md` and `2026-11-18-explorer-scatter-design.md`.

## Why

The tables and the scatter show one mean per job. Two jobs with the same mean SM can behave very
differently: one runs steadily, the other alternates between full load and idle. The job page shows
that shape, but only for one job at a time. Compare puts a few jobs on the same axes.

## Goals

- Tick 2 to 4 jobs in the Explorer, press Compare, and see SM activity over time for each, aligned at
  job start.
- Per job: a line for the mean across its GPUs and a band from the lowest to the highest GPU.
- A URL that reopens the same comparison.

## Non-goals

- Metrics other than SM. The job page has the other seven charts, one click away.
- More than 4 jobs, or comparing groups.
- Adding jobs to the comparison from the scatter. A dot click still opens the job page.
- Per-GPU lines. The job page has them.

## Anti-goals (a failure even if it works)

- Querying Prometheus on a tick, a filter change or a page load. Only a button press queries.
- Drawing jobs at different resolutions side by side. A 30 s line looks more jagged than a 5 min line
  of the same workload.
- Missing samples drawn as zero, or a mean over 3 of 8 GPUs that looks like a mean over 8.

## Choosing jobs

- The Jobs table and the job lists inside expanded groups get a first column of checkboxes. The box is
  disabled, with a tooltip giving the reason, for jobs that never started or have no GPU.
- At 4 ticked jobs the remaining boxes are disabled: "Compare takes up to 4 jobs".
- While at least one job is ticked, a bar shows the ticked jobs as removable chips (`<jobid> <name>`),
  a **Compare** button (enabled from 2 jobs) and **Clear**.
- The checkbox column appears only when Prometheus is configured: `/api/jobstats/jobs` gains the
  `timeseries` flag the detail route already has. It is not a sortable column.
- A tick stores `{key, jobid, submit, name}`, because the job's row may leave the loaded data. The key is
  `jobid@submit`, the existing row key. Ticks survive filter, sort, view and range
  changes, because the usual path is to search for one job, tick it, then search for another. Reset
  clears the filters and keeps the ticks. A page reload drops them.

## The compare page

URL: `jobstats?compare=<jobid>@<submit>,<jobid>@<submit>[,...]&step=<auto|30|60|120|300>&agg=<avg|max>`.
It is a third top-level view beside the Explorer and the job page, reached with `history.pushState`, so
Back returns to the Explorer as it was, ticks included.

From top to bottom:

1. A "← all jobs" link, as on the job page.
2. A control bar: Resolution, Aggregation (Average or Peak) and a **Draw** button, with the same choices
   as the job page. Pressing Compare in the Explorer draws at once. Opening or reloading the URL
   shows the page with Draw unpressed. The URL takes the new resolution and aggregation on Draw, not
   when a select changes. As on the job page, Aggregation is disabled at 30 s and at auto, which always
   average.
3. A table, one row per job: job id (link to its page), user, name, state, GPUs, elapsed, stored GPU %
   and stored SM. It is filled by the Draw response; before that it lists only the job ids from the URL.
4. One status line: the step used, the aggregation, and whether the server coarsened the step.
5. One small chart per job, stacked, in the order ticked. All share the same x range (0 to the longest
   job that has samples) and the same y range (0 to 100 %), so shapes line up vertically.
   The last response stays in memory. Coming back to the same URL from a job page redraws it without a
   request. If the server is busy (503 with `Retry-After`), the press is retried up to 3 times, as the
   Explorer's own load does.
6. Hovering any chart moves a crosshair in all of them to the same time since job start. Each readout
   gives time, mean, min, max and the number of GPUs reporting, for example
   `3.20 h: mean 41.2 %, GPUs 12.0 to 63.5 %, 8 of 8 reporting`. Past a job's end it says "ended", or "no data yet
   (running)" for a running job. Inside a gap it says "no samples".

**Difference from the mockup (my call):** the mockup overlays the jobs in one chart. This draft stacks
them, because two overlapping bands are already hard to read in the mockup and four would not be
readable. Aram confirmed stacked charts on 2026-12-25.

What the charts must say:

- A gap in the samples breaks the line and the band, using the job page's rule (more than 2.5 steps).
- Where fewer GPUs report than the job allocated, the stretch is shaded and the chart header says
  "some GPUs missing for part of the run". The first and last points of a run are exempt when it has
  more than 2 points: nodes are scraped at different moments, so a multi-node job starts and ends
  unevenly.
- A job with no SM samples says "No SM data for this job". Expected for jobs before GPM was enabled
  (2026-10-28), past the 180 d retention, or on nodes Prometheus does not scrape (gpu09, ap-rtx).
- A running job is labelled "running"; its line ends at the time of the request.
- When the aggregation used is Peak, the header says "mean of per-GPU peaks", because that is what the line shows.
- A one-GPU job has a line and no band.

## Server

New route `GET /api/jobstats/compare?jobs=<jobid>@<submit>,...&step=<s|auto>&agg=<avg|max>`, in the same
Blueprint and under `@_contained`.

One request covers all jobs so that the server can pick one step for them. The existing per-job route
picks a step from one job's length (`choose_step`, `jobstats_prom.py:67`) and runs 11 queries
(`build_queries`, `:84`); Compare needs one query per job.

- Validate: 2 to 4 distinct `jobid@submit` pairs, each checked by the rules `_job_args` applies today
  (split into a helper both routes use);
  `step` and `agg` as on the time-series route. Anything else is 400. No Prometheus URL is 404.
- Look the jobs up through the 60 s detail cache, with one sacct call for all that are not in it, so a
  request takes the sacct slot at most once. Start, end, raw id and GPU count come from there,
  never from the client.
- Step: `choose_step(longest span, requested, gpus=largest allocation)`. One step for every job.
  With `auto`, or when the step used is 30 s, the aggregation is `avg`, as today. The response's `agg` is
  the one used, and the page's texts follow it.
- Range: each job is queried from its start to the first whole step at or after its end. Ending at the
  job's end would drop the last partial window, and a job shorter than the step would come back empty
  (seen live: a 201 s job with a stored SM of 11.1 % gave 0 series at 300 s). A point at t covers
  (t - step, t]; the last one is placed at the job's end.
- Queries: only the SM series from `build_queries`, one per job, one after another, inside one hold of
  the existing `_slot`, with the configured selector. The 10 s per-query timeout applies, and one 45 s
  deadline covers all the queries. With the 10 s sacct timeout, a request ends well inside gunicorn's
  120 s. A busy slot is 503 with `Retry-After`, as today.
- Shape per job: group the per-GPU samples by timestamp and return
  `points: [[t_since_start, mean, min, max, n], ...]`. Computing these from one query keeps the four
  numbers consistent. Values have 1 decimal.
- Response: `{step_s, requested_step, coarsened, agg, span_s, jobs: [...]}`. Each job is
  `{jobid, submit, row, running, span_s, gpus_expected, gpus_seen, points, error}`, in request order. `row` is
  the normal Explorer row.
- Failures: a job that is unknown, not started or has no GPU gets `error` and empty `points`, and the
  others still draw. A Prometheus or sacct failure fails the whole request with 503.
- Cache: each finished job's points go into `_ts_cache` on their own, keyed by
  `("compare", jobid, submit, step_s, agg)`, within its existing limits. Rows and errors are never cached
  there: that cache has no expiry, and a row read just after a job ends may not have its summary yet.

Measured on 2026-12-25 against the live Prometheus (one SM query per job, automatic step):

| Job | Step | Series | Points | Response | Time |
|---|---|---|---|---|---|
| 1 GPU, 120.2 h | 300 s | 1 | 1,442 | 47 KiB | 8 ms |
| 8 GPUs, 48.8 h | 120 s | 8 | 11,712 | 372 KiB | 14 ms |

So the job lookup in sacct, not Prometheus, will set the wait.

## Known limits

- A short job beside a long one gets few points: at the 300 s step a 10 min job has 2. The
  chart header says "only N points at this step" below 20 points and suggests a finer resolution or
  the job page. Ticking such a pair is allowed.
- Jobs without SM data can be ticked; the page says so when it draws.
- The drawn SM mean can differ slightly from the stored SM in the table. They come from different
  calculations over the same samples.

## Tests

- Python, with Prometheus and sacct faked: request validation (1, 5, duplicate and malformed jobs); one
  shared step from the longest job; one query per job; mean, min, max and n at timestamps where a GPU
  is missing; multi-node GPUs that share a minor number; raw id for array tasks; one bad job among good
  ones; a job shorter than the step; busy and timeout; one sacct call for several jobs; points cached for
  finished jobs only, with the row read fresh.
- JS core under node: selection rules (cap, disabled reasons, toggle), parsing and writing the
  `compare` URL, splitting points into segments at gaps, readout text including "ended".
- Browser: the repo's `verify` skill, for ticking, comparing, Back with ticks kept, and a reload that
  makes no request to `/api/jobstats/compare`.
- Live: an 8-GPU job against a 1-GPU job; a running job; a job on gpu09; an array task.

## Files

- `jobstats_prom.py`: `fetch_compare_series`. `jobstats_web.py`: the route.
- `static/jobstats-core.js`: selection, URL and segment helpers.
- `static/jobstats-compare.js` (new): the stacked charts.
- `static/jobstats.js`: checkbox column, selection bar, routing (`job`, then `compare`, then Explorer) and
  the page around the charts. `static/jobstats.html`,
  `static/jobstats.css`: markup, styles and new `?v=` tags.

## Left to the builder

Colors (reuse the `JobstatsCharts` palette), chart height, bar placement, the shading style, and whether
the axis code is shared with `jobstats-charts.js` or repeated.
