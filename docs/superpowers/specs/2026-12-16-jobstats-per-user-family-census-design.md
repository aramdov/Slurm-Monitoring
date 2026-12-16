# Explorer: GPU-only rows, per-user groups and a family census (jobstats phase D)

Date: 2026-12-16. Branch: `bcm11-jobstats`, base commit `7309c9a`.
Builds on `docs/superpowers/specs/2026-11-18-explorer-scatter-design.md` (row cap, gzip, one filter
implementation in the browser) and `2026-11-26-explorer-scatter-axes-design.md`, which stay in force
where this document is silent. Reviewed recommendation: the session plan of 2026-12-16 (Claude Opus),
verified against the code at `7309c9a`. Line numbers below are for that commit.

This document is phased as numbered commits. Commit 2 (the `gpus=1` filter) is specified for building
now. Commits 3 to 10 are at design level and get their own short addendum or spec before building.

## Intent

The Groups view answers "which job names use the most GPU time and how well". People want a census
from it: which (user, family) pairs hold the cluster's GPU-hours, at what tensor-core use, and which
of them are new since the last look. Three things stop that today.

1. **The row cap loses GPU jobs.** `MAX_ROWS = 60000` (`jobstats_web.py:41`). The handler sorts newest
   first and serves `selected[:MAX_ROWS]` (`jobstats_web.py:580-587`), so the cut drops the oldest rows
   of every kind. On 2026-12-16 the live API for the last 48 days answered `truncated: true`,
   `total: 75803`, 60,000 rows served. Most rows are not GPU jobs: in a 41-day sacct dump only 25,977
   of 54,528 rows had a GPU. The census only needs the GPU rows, and they fit under the cap.
2. **Groups mix users.** `groupKey` (`static/jobstats-core.js:220-225`) keys on name, array or family
   only. Only 2 of 1,683 families in the dump span more than one user, but those 2 hold 4,604 of
   53,836 GPU-h. `by=name` has the same collision.
3. **No census output.** There is no share-of-window column, no low-tensor-core total, no export and
   no way to tell which families are new.

## Goals

- A `gpus=1` request parameter that keeps only GPU rows before the cap, and page wiring that uses it
  when the GPU filter already excludes zero-GPU jobs (commit 2).
- A per-user toggle that composes with `by=name|array|family` (commits 3-6).
- Share and low-tensor-core aggregates per group, a census strip, and JSON/CSV download (commits 5-6).
- Search tokens for numeric bounds, negation, family and name globs, and quoting (commit 7).
- A `partition` field, a read-only family labels file, and a CLI census (commits 8-10).
- Every existing URL draws what it draws today. New parameters default off.

## Non-goals

- Moving the filter language to the server. The 2026-11-18 decision stands: one implementation, in
  `jobstats-core.js`.
- Reducing sacct output. `gpus=1` filters after sacct returns; see "Known limits".
- A daily rollup or a database of summaries. Windows over 90 days go through the CLI by chunking.
- Hard-coded exclusions of short or GPM-less jobs. 5,126 jobs under 5 min hold 228 of 54,074 GPU-h;
  jobs with no tensor-core value are 4 jobs and 8.7 GPU-h. Both are small enough to show, and
  `elapsed>=300` becomes a search token for anyone who wants them gone.
- Cross-kind OR and regular expressions in search.

## Anti-goals (a failure even if it works)

- A GPU-only response that looks like the whole range. The envelope says `gpu_only`, and the page
  text says "GPU jobs" when it is set.
- Shares computed over a truncated set without saying so.
- Usernames or labels committed to git. Exports and the labels file live under `data/` (gitignored).

## Commit 2: `gpus=1` on `/api/jobstats/jobs`

### What exists

`api_jobstats_jobs` (`jobstats_web.py:562-587`) validates `from`/`to`, calls `explorer_rows(from_ms,
to_ms)` (`:492-512`), runs `filter_window` (`:573`), counts summary states over the window (`:574-579`),
sorts newest first (`:580`) and returns:

```
{"jobs": selected[:MAX_ROWS], "counts": {...}, "window": {...},
 "truncated": len(selected) > MAX_ROWS, "total": len(selected), "generated_at": ..., "source": "sacct"}
```

`explorer_rows` caches the full row list per outward-rounded window in `_explorer_cache`
(`jobstats_web.py:77`, `:496-511`). The cached list is shared between requests and must not be mutated.

On the page, `load()` (`static/jobstats.js:216-252`) fetches
`"api/jobstats/jobs?from=" + from + "&to=" + to` (`:229`), stores the body in `st.data` and marks it
with `st.dataFor = rangeSig()` (`:246-247`). `render()` (`:308-317`) and `route()` (`:842`) compare
`st.dataFor` with `rangeSig()` (`:845`) to decide whether the data in hand fits the controls. The GPU
filter (`st.gpus`, values `all`, `0`, `1`, `2-7`, `8+`, `:161`) is applied in the browser by
`gpuCountMatch` (`static/jobstats-core.js:80-88`) on `alloc_gpus`. The truncation notice is at
`static/jobstats.js:250` and the range line in `renderStats` at `:371-384`.

### Server decision

- `gpu_only = request.args.get("gpus") == "1"`. Any other value (`0`, `true`, `yes`, empty, absent) is
  the default. No 400 for unknown values: the parameter is a hint, and the page sends only `1`.
- The filter runs after `explorer_rows()` returns and before `filter_window`:

  ```python
  rows, unparsed = explorer_rows(from_ms, to_ms)
  if gpu_only:
      rows = [r for r in rows if r["alloc_gpus"] > 0]     # new list; the cached one is untouched
  selected = filter_window(rows, from_ms / 1000, to_ms / 1000, time.time())
  ```

  The cache keeps all rows per window, so one cache entry serves both kinds of request. No second
  cache and no change to the cache key.
- Because the filter runs first, `counts`, `total` and `truncated` describe the filtered set, and the
  `MAX_ROWS` cap applies after filtering.
- `counts.unparsed` stays the number of sacct lines that did not parse in the queried window. Those
  lines have no `alloc_gpus`, so they cannot be split; the value is the same with and without
  `gpus=1`.
- Never-started rows have no allocation. Checked on the live API on 2026-12-16 (1-day window): 165
  never-started rows, none with `alloc_gpus > 0`. So `counts.not_started` is 0 under `gpus=1`. This
  matches the page: the GPU filters `1`, `2-7` and `8+` already hide those rows.
- The envelope gains `"gpu_only": true` or `"gpu_only": false` on every 200 response. Without
  `gpus=1`, every existing key and value is unchanged; `gpu_only: false` is the one added key. Error
  responses are unchanged.
- The parameter is parsed and the filter applied only in this handler. The detail and time-series
  routes do not take it.

### Page decision

- `jobstats-core.js` exports `GPU_ONLY_FILTERS = ["1", "2-7", "8+"]` and
  `jobsQuery(fromMs, toMs, gpuSel)`, which returns
  `"api/jobstats/jobs?from=" + Math.floor(fromMs) + "&to=" + Math.floor(toMs)`, plus `"&gpus=1"` when
  `GPU_ONLY_FILTERS.includes(gpuSel)`. A pure function, so the URL rule is tested through `run_js`
  without a DOM.
- `load()` fetches `C.jobsQuery(from, to, st.gpus)` instead of building the URL inline at `:229`.
- The data signature includes the flag. A new `dataSig()` returns
  `rangeSig() + (C.GPU_ONLY_FILTERS.includes(st.gpus) ? "|gpu" : "")`. It replaces `rangeSig()` at the
  three places that compare or record data identity: `load()` (`:219`), `render()` (`:312`) and
  `route()` (`:842`). `rangeSig()` stays for its other meaning (which range is selected).
- Refetch rule: moving between a GPU-only value (`1`, `2-7`, `8+`) and `all`/`0` changes `dataSig()`
  and refetches. Moving between two GPU-only values, or between `all` and `0`, does not.
  - `update(changes)` (`:856-859`) takes `const before = dataSig()` before `Object.assign`, renders,
    then calls `load()` when `dataSig() !== before`. `render()` returns early while the data does not
    match, and `load()` clears the tables, the stats and the scatter because `st.dataFor !== sig`
    (`:220`), so stale rows or dots are not shown under the new filter, even if the fetch fails.
    `clearTables()` empties `#js-scatter-wrap` and drops the scatter handle for this. `load()` bumps `loadSeq`, so a fetch still in flight for the old
    signature is dropped (`:235`).
  - The Reset handler (`:882-886`) takes `before` before `Object.assign(st, DEF, ...)`, then calls
    `reload()` when the range changed or `dataSig() !== before`, else `update({})`.
  - Browser back/forward goes through `route()`, which already loads when the signature differs.
- Results on screen do not change for any filter value, apart from rows that the cap used to drop.
  `1`, `2-7` and `8+` exclude zero-GPU rows in `gpuCountMatch` anyway, and `all`/`0` keep today's
  request.
- Text follows `body.gpu_only` (what the server did), not `st.gpus`:
  - Truncation notice (`:250`): "Showing the newest X of N GPU jobs in this range. Narrow the range to
    see the rest." when `gpu_only`; today's text otherwise.
  - `renderStats` range span (`:379-383`): label "range: N GPU jobs" and tooltip "Every GPU job sacct
    returned for the range, before search and filters" when `gpu_only`. The "never started" part is
    left out when `gpu_only`, since those rows are not in the set and would always read 0.
- Asset versions: `m7-ax` moves to `m8-gpu` on all five references (`static/jobstats.html:9`,
  `:160-163`). `build-stamp.js?v=build-1` is not a jobstats asset and does not change. The two tests
  that pin the string change with it: `test_asset_versions_bumped`
  (`tests/test_jobstats_js.py:1023-1028`) and `test_page_loads_charts_script_with_new_version`
  (`:527-532`).

### Tests (written first, seen failing, then the code)

Python, `tests/test_jobstats_web.py`, new class `GpuOnlyTests(RouteTestBase)` next to `LimitTests`
(`:410`). Fixture text mixes GPU rows (`sacct_line` default TRES has `gres/gpu=1`) and CPU rows
(`tres="billing=4,cpu=4,mem=16G,node=1"`), all inside the window used by `LimitTests.URL` (`:476`).

- `test_gpu_only_keeps_gpu_rows`: 3 GPU and 4 CPU rows; `URL + "&gpus=1"` returns the 3 GPU job ids,
  every row has `alloc_gpus > 0`, `total == 3`, `truncated` false, `gpu_only` true.
- `test_counts_after_filter`: same text with one GPU row `comment="JS1:Short"` and one CPU row
  `comment="JS1:Short"`, plus a never-started CPU row (`start="None"`, `elapsed="0"`). With `gpus=1`:
  `counts.short == 1`, `counts.missing == 2`, `counts.not_started == 0`. Without: `short == 2`,
  `not_started == 1`.
- `test_cap_applies_after_filter`: 8 GPU rows and 8 CPU rows, CPU rows newest, with
  `patch.object(jw, "MAX_ROWS", 10)`. Default request: `truncated` true, `total == 16`, 10 rows served,
  and fewer than 8 GPU rows among them. With `gpus=1`: `truncated` false, `total == 8`, 8 rows served,
  all GPU.
- `test_cap_truncates_filtered_set`: 12 GPU rows and 3 CPU rows, `MAX_ROWS` patched to 10, `gpus=1`:
  `truncated` true, `total == 12`, 10 rows, newest first.
- `test_default_unchanged`: one fixed text; the default response minus `generated_at` equals the
  response for `gpus=0`, `gpus=yes`, `gpus=` and `gpus=10`. Each has `gpu_only` false and the CPU rows
  present. The key set is exactly today's keys plus `gpu_only`.
- `test_gpu_only_shares_cache`: one `FakeSacct`; a default request then a `gpus=1` request for the
  same window make one sacct call, and a third default request after that still returns the CPU rows
  (the cached list was not mutated).
- `test_explorer_response_shape` (`:578`) gains `self.assertFalse(body["gpu_only"])`; nothing else in
  it changes.

JS, `tests/test_jobstats_js.py`:

- `JsExplorerTests.test_jobs_query`: through `run_js`, `core.jobsQuery(1000.7, 2000.2, sel)` for
  `sel` in `all`, `0`, `1`, `2-7`, `8+`, `"bogus"`, `undefined`. Expect
  `api/jobstats/jobs?from=1000&to=2000` for the first two and the last two, and the same plus
  `&gpus=1` for `1`, `2-7`, `8+`. Also `core.GPU_ONLY_FILTERS` equals `["1", "2-7", "8+"]`.
- `JsPageWiringTests.test_jobs_fetch_uses_query_helper`: `jobstats.js` contains
  `fetch(C.jobsQuery(` and no longer contains `"api/jobstats/jobs?from="`; it contains
  `function dataSig()`, and `rangeSig()` no longer appears in `st.dataFor = ` assignments.
- `JsPageWiringTests.test_gpu_only_text`: `jobstats.js` contains `" GPU jobs in this range"` and
  `"Every GPU job sacct returned"`.
- Version string updates in the two pinned tests above.

Full suite and `-p 'test_jobstats*.py'` pass. Rendering is not checked by the suite; by hand on bcm11:
48-day range with GPU filter `1` shows no truncation notice; switching to `all` refetches and shows
the notice with "of 75,803 jobs" or similar; `1` to `8+` does not refetch (no "Loading jobs" message);
back/forward across the switch; Reset from `8+`.

### As built

- `gpu_only` is on every 200 response, as above (`false` by default). The default response is not
  byte-identical to `7309c9a`: it has this one extra key, and every other key and value is unchanged.
- The `before`/`after` check lives inline in `update()` and in the Reset handler. No shared helper.
- The truncation notice picks between the literals `" GPU jobs in this range"` and
  `" jobs in this range"`, so the wiring test can match the first one exactly.
- `test_counts_after_filter` builds its never-started row with `start="None"`, `elapsed="0"`, an
  `end` inside the window and state `CANCELLED by 1001`, like `test_explorer_response_shape`.
- The fixture helper `gpu_cpu_text` in `tests/test_jobstats_web.py` builds GPU and CPU rows for all
  `GpuOnlyTests`. Row ids set start and end, so a larger id sorts newer.
- Test count: 188 jobstats tests at `7309c9a`, 197 after this commit (6 new and 1 changed Python
  test, 3 new JS tests).

### Known limits

- `gpus=1` does not shrink sacct output: the query and `parse_sacct` still read every row. A 90-day
  window can still exceed `SACCT_MAX_BYTES = 32 MiB` (`jobstats_web.py:37`) or
  `SACCT_TIMEOUT_S = 10` (`:36`) and answer 503 "too_large" or "sacct timed out". Estimated from the
  41-day dump: comments are about 24 MB at 90 days and the other fields about 13 MB (inferred, not
  measured at 90 days). Fixes, later and separate: drop zero-GPU rows inside sacct (no per-TRES filter
  in `sacct` 25.05 that we know of), split the window into two sacct calls, or the rollup from the
  2026-11-18 order, step 5.
- Switching `all` to `1` refetches even when the `all` data in hand was complete. Reusing it is a
  possible later optimisation; the refetch hits the server cache for 60 s (`CACHE_TTL_S`, `:43`).

## Commit 3: family key strips trailing separators

Today `family` replaces digit runs with `#` (`jobstats-core.js:223`, `jobstats_web.py:416-421`). The
census script also strips trailing `[#_\-.]` and maps an empty result to `(num)`. On the dump that
turns 1,686 groups into 1,669; the merged groups hold 54 GPU-h. Adopt it in both JS and Python:

```
key = name.replace(/\p{Nd}+/gu, "#").replace(/[#_\-.]+$/, "") || "(num)"
```

No URL carries a group key, so old links are not affected. Tests: extend
`AggregateTests.test_group_keys` (`tests/test_jobstats_web.py:382-389`) with `run_7` -> `run`,
`123` -> `(num)`, `a.b-` -> `a.b`; the parity tests (`tests/test_jobstats_js.py:122-150`) cover JS and
Python agreeing on the random rows. The `#js-famwarn` text (`static/jobstats.html:123`) gains one
sentence about the trailing strip.

## Commit 4: per-user grouping in core

- `groupKey(row, mode, perUser)` returns `user + "\u001f" + key` when `perUser` is true, else today's
  key. A string, so it works unchanged as a `Map` key in `groupRows`, in `st.open`
  (`static/jobstats.js:459`, `:527`) and in `tr.dataset.key` (`:529`).
- `groupRows(rows, mode, perUser)` collects `g.users` (a sorted `[user, count]` list) the way it
  collects `g.names` (`jobstats-core.js:236`), whatever `perUser` is. Group order unchanged.
- `scatterColors(points, mode, perUser)` passes the flag through (`jobstats-core.js:575-588`), so
  scatter colours follow the same groups.
- Python `group_key(row, mode, per_user=False)` matches, for the parity tests.
- Tests: `perUser` false gives byte-identical groups to today on the parity fixture; a fixture with
  `alice` and `bob` sharing a name gives two groups with `perUser` true and one with false;
  `g.users` lists both in the merged group.

## Commit 5: share and low-tensor-core aggregates

New fields on each group, computed in the browser (Python mirror for parity):

- `share`: `g.agg.gpu_hours / C.aggregate(st.data.jobs).gpu_hours`, the group's share of all GPU-h in
  the response, before search and filters. Computed once per render in `renderStats` scope
  (`static/jobstats.js:371-384`).
- `low_tc_gpu_hours`: sum of `gpu_hours` over `ok` rows with `tc != null && tc < LOW_TC_PCT`. `LOW_TC_PCT` is a
  new exported constant near `NOTE_LIMITS` (`jobstats-core.js:410`), in percent like every dashboard
  value. Its value comes from `~/docs/jobstats/CONTEXT.md` thresholds at build time.
- `fp32_over_tc_gpu_hours`: sum of `gpu_hours` over `ok` rows with `fp32 != null && tc != null &&
  fp32 > tc`.
- Both rules need non-null operands. A missing field is `null` (`derive_metrics`, "Missing data is
  None, never 0"), and in JS `null < 5` and `10 > null` are both true. `filterRows` guards the metric
  filter the same way (`jobstats-core.js:119-120`). Python mirrors the guard. Test: an `ok` row with
  `tc` null and `fp32` set adds nothing to either sum, in JS and in Python.
- GPU-h in the dashboard is allocated GPU-h. The census figure in earlier notes corresponds to
  `summarized_gpu_hours` (`jobstats-core.js:188`). Both are shown; the census strip labels them.
- Weighting needs no change: `aggregate` already weights means by `elapsed_s x field_gpus[key]`
  (`jobstats-core.js:191-200`).
- When `st.data.truncated` is true, share cells carry a mark and a title "range truncated; share is
  of the rows served".

## Commit 6: UI toggle, columns, census strip, URL

- A "per user" toggle `#js-peruser` beside `#js-by`, URL key `peruser=1` (default off, written only
  when on). `split` is taken by the scatter (`static/jobstats.js:170`).
- `GCOLS` (`:388`) gains "User(s)" (one name, or "N users" with the list in a title), "Share",
  "Low-TC GPU-h" and "FP32>TC GPU-h".
- Census strip above the Groups table, from `renderStats`: total GPU-h, summarized GPU-h, low-TC
  GPU-h, FP32>TC GPU-h, and the number of groups at or above 60 GPU-h.
- "Download JSON" and "Download CSV" build a file in the browser from
  `sortGroups(C.groupRows(...))` (`:416`). No server route.
- Asset version bump on all five references and the two pinned tests.

## Commit 7: search tokens

Today: tokens split on whitespace (`jobstats-core.js:35`), free terms are name substrings (`:99-101`),
an unknown `foo:bar` silently becomes a name term (`:41-42`), and tokens of one kind are OR'd (`:90`).
One commit each, in this order, each test-first:

1. Tokenizer refactor, behaviour-identical: one exported `tokenize(q)` that still splits on
   whitespace (`String(q || "").match(/\S+/g) || []`), used by `parseQuery` and by the token chip toggle
   (`static/jobstats.js:919-926`). `test_free_text_and_tokens` (`tests/test_jobstats_js.py:181-207`)
   passes unchanged before any new syntax lands.
2. Numeric tokens: `tc<5`, `gh>=60`, `elapsed>=300`, `gpus>=8`. One regex branch in `parseQuery` over
   the `FILTER_METRICS` keys plus `gh` (`gpu_hours`), `elapsed` (`elapsed_s`) and `gpus`
   (`alloc_gpus`); operators `< <= > >= =`. All numeric tokens are AND'd in `filterRows`. A row
   without the value never matches, like the metric filter today.
3. Negation: `-user:x`, `-term` go into `out.not` and exclude matches.
4. `family:` and `name:` with globs, reusing `globRe` (`jobstats-core.js:48`) and `groupKey`.
5. Quoting: `name:"a b"` and `"a b"` keep spaces. `tokenize` switches to
   `/(?:[a-z]+:)?"[^"]*"|\S+/gi`. This changes how any query with a quoted phrase parses: today
   `"a b"` becomes the two terms `"a` and `b"`, which match a job named `"a xx b"`; after this step it
   is one term and does not. A regression test pins both the new grouping and that a query without
   quotes tokenizes as before.
6. `partition:` once commit 8 lands.
7. A hint line under the search box for unknown token kinds, instead of the silent name match.

Compatibility: a name that starts with `-` or looks like `tc<5` parses differently, and so does a
query that holds a quoted phrase (step 5). Quoting escapes the first two.

## Commit 8: partition field

`SACCT_FIELDS` (`jobstats_web.py:32-33`) gains `Partition%64`; `N_FIELDS` (`:34`) goes to 13 and the
test helper `sacct_line` gains a field. The row gets `partition`. `SubmitLine` and `WorkDir` stay off
the list endpoint: in the 41-day dump they were 20.5 MB against 11 MB for comments, which would push
the sacct size limit closer. They may go on the detail endpoint only.

## Commit 9: family labels

- File `data/jobstats_family_labels.json` (`data/` is gitignored, per `AGENTS.md`), keyed
  `user + "\u001f" + family`, values `{framework, model, kind, low_tc_reason, labeled_at, source}`.
- `GET /api/jobstats/labels` serves it read-only (empty object when the file is absent). No write
  route.
- Groups view gets a "Label" column when `peruser=1` and `by=family`.

## Commit 10: CLI census and export

- `scripts/jobstats_census.py`, modelled on `scripts/check_waiting_against_sacct.py`. It calls
  `/api/jobstats/jobs?gpus=1` and reuses `jobstats_web.aggregate` and `group_key`. No second decoder.
- Windows over 90 days are split into chunks and de-duplicated on the row key `jobid@submit`
  (`jobstats_web.py:330`). Summaries exist only for jobs that ended after 2026-10-29 19:10 UTC
  (`HOOK_LIVE_S`, `jobstats-core.js:27`); the CLI says so when the window starts earlier.
- `--unlabeled --min-gpu-hours N` lists (user, family) pairs above the floor with no entry in the
  labels file, so labelling runs only on new families.
- Output goes to stdout or a path under `data/`. Never into the repo.

## Risks

- `groupRows` reruns on every render; `filtered()` is cached (`static/jobstats.js:255-262`) but the
  grouping is not. Fine at 60,000 rows by expectation, not measured. Measure in commit 4.
- Usernames are already in every row. The service binds `127.0.0.1:19527` (`deploy/bcm11/run.sh`).
  Exports and labels hold names: keep them out of git.
- Old URLs: unknown `by` falls back to `name` (`static/jobstats.js:173`) and new parameters default
  off, so old links draw as today.
- Adding sacct fields changes `N_FIELDS` and the parser; commit 8 must update every test fixture
  that builds sacct lines.

## Tests (all commits)

Python unittest drives node for the JS (`tests/test_jobstats_js.py`, parity at `:122-150`); server
tests in `tests/test_jobstats_web.py` (group keys at `:382`). Each commit adds its tests first. Run
from the repo root:
`SLURM_DASHBOARD_DISABLE_RECORDER=1 .venv/bin/python3 -m unittest discover -s tests`
(188 jobstats tests pass at `7309c9a`).

## Left to the builder

For commit 2: the exact placement of `dataSig()` and whether the `before`/`after` check lives in
`update()` or in a small helper used by both `update()` and Reset; the test names; whether the GPU and
CPU fixture rows share a helper. For later commits: the numbers behind `LOW_TC_PCT` and the
60 GPU-h strip floor (from `CONTEXT.md`), column order, and the CSV column names.
