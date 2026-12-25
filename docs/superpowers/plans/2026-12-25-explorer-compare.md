# Explorer Compare Implementation Plan

**Goal:** Tick 2 to 4 Explorer jobs and see their SM activity over time in stacked charts on shared axes.
**Spec:** `docs/superpowers/specs/2026-12-25-explorer-compare-design.md`
**Execution:** inline, test-first, on `feature/jobstats-scatter`; one Fable 5.2 review of the whole diff at the end.
Not part of this plan: merging into `bcm11-jobstats`, restarting `slurm-dashboard-aram`, pushing.

## Review focus

- A job shorter than the shared step still draws its samples.
- A GPU missing for part of a run is visible, and never counted as zero.
- Opening, reloading or going Back to a compare URL sends no request.
- Ticks survive Back, Reset, filters and range changes.
- A response that arrives after leaving the page is dropped.

## Tasks

- [x] **1. Prometheus fetch.** `fetch_compare_series(url, jobs, step_s, agg, selector="", deadline_s=45)` in
  `jobstats_prom.py`; `jobs` is `[(raw_id, start, end)]`, the result `[{"gpus_seen", "points"}]` in order.
  Tests in `tests/test_jobstats_prom.py`.
- [x] **2. Route.** `job_details(pairs)` (one sacct call), a submit validator shared with `_job_args`,
  `GET /api/jobstats/compare`, and `timeseries` on `/api/jobstats/jobs`. Tests in `tests/test_jobstats_web.py`.
- [x] **3. Core helpers.** `compareBlock`, `compareToggle`, `parseCompare`, `compareSearch`,
  `compareSegments`, `compareMissing`, `compareReadout`, `compareNotes` in `jobstats-core.js`.
  Tests in `tests/test_jobstats_js.py`.
- [x] **4. Charts and page.** `static/jobstats-compare.js`, then the checkbox column, bar, routing and page in
  `jobstats.js`, with markup, styles and `?v=` tags.
- [x] **5. Verify.** `scripts/verify.sh`, a private copy with real clicks, then the branch review.
