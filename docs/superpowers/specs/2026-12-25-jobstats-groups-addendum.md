# Groups: family key, per-user option and waste figures (addendum)

Date: 2026-12-25. Branch: `feature/jobstats-scatter`, base commit `1cbd373`.
Builds on `docs/superpowers/specs/2026-12-16-jobstats-per-user-family-census-design.md`, commits 3, 4
and 5. That spec stays in force where this one is silent. Where they differ, this one wins.

Scope: `static/jobstats-core.js`, and `aggregate()` and `group_key()` in `jobstats_web.py`, with
their tests. No change to `jobstats.js`, the html or the css. The page redesign consumes what is
defined here. CSV and JSON export, search tokens and labels (old commits 6 to 10) stay out.

## Owner's view

"Groups helps look at categorized workloads kind of because people submit many jobs with basically
the same job name but some identifier at the end that increments/changes." Formal Unix or Slurm
groups do not cover every team, so grouping by name stays the main way. Per-user is an option and is
off by default.

## State of the code at `1cbd373`

Commit 2 of the old spec (`gpus=1`) is built. Commits 3, 4 and 5 are not. Current places:

| Thing | Where now |
|---|---|
| JS `aggregate` | `static/jobstats-core.js:186-227` |
| JS `groupKey`, `groupRows` | `static/jobstats-core.js:229-234`, `:237-262` |
| JS `scatterColors` | `static/jobstats-core.js:676-693` |
| JS `NOTE_LIMITS` | `static/jobstats-core.js:419` |
| Python `aggregate`, `group_key` | `jobstats_web.py:380-415`, `:418-423` |
| Python `LOW_DUTY_PCT = 20` | `jobstats_web.py:69` |
| Group key test | `tests/test_jobstats_web.py:382-388` |
| JS and Python parity tests | `tests/test_jobstats_js.py:122-148` |
| Page callers of `groupRows` | `static/jobstats.js:572`, `:1145` |
| Family warning text | `static/jobstats.html:129` |
| Groups columns `GCOLS` (22 entries) | `static/jobstats.js:449-474` |

The old spec's line numbers for these are out of date. Its design for commits 3 to 5 still fits the
code, with the changes below.

## Live data check

One read of the live API on 2026-12-25: `/api/jobstats/jobs`, last 30 days, `gpus=1`. The response
was not truncated. 31,794 started GPU jobs, 58 users, 48,880 allocated GPU-h. 21,982 jobs have a
summary (`ok`), and they hold 40,690 GPU-h. No `ok` row had a null `gpu_pct`, `sm`, `tc`, `fp32` or
`low_duty_gpus`, and `summary_gpus` equalled `alloc_gpus` on every `ok` row.

### How well the family key merges names

Groups are counted per (user, key).

| Key | Groups | Groups with one job | GPU-h in one-job groups |
|---|---|---|---|
| Exact name | 6,764 | 5,016 | 10,517 (21.5 %) |
| Family today (digit runs to `#`) | 4,574 | 2,688 | 5,098 (10.4 %) |
| Plus trailing strip (old commit 3) | 4,483 | 2,577 | 5,077 (10.4 %) |
| Plus hex ids (this addendum) | 4,470 | 2,562 | 5,054 (10.3 %) |

- 91.9 % of jobs land in a family with at least two jobs. With exact names it is 84.2 %.
- The top 50 families hold 65.9 % of the GPU-h, the top 200 hold 87.3 %. 124 families have 60 GPU-h
  or more. 3,371 families have under 1 GPU-h.
- So the digit rule already does most of the work. Run numbers, seeds, dates, timestamps and
  numeric parameters such as `lr3e4` all collapse, because they are digits.

### Where it fails

| Name shape | Found | Handled |
|---|---|---|
| Run number, seed, counter at the end (`run_7`) | 3,167 distinct names, 16,484 GPU-h | Yes, by digits to `#` and the trailing strip |
| Dates and timestamps made of digits | 1 name | Yes |
| Parameter values (`lr3e-4`, `bs64`, `ep10`) | 746 names with a keyed value, 3,898 GPU-h | Yes, when the value is digits |
| Decimal against whole number (`1B` and `1.5B`) | 12 groups that could be 6, 20 GPU-h | No. Left alone, see below |
| Hex ids and hashes (`eval_3fa9c1...`) | 23 names; 15 groups that should be 2, 22 GPU-h | No today. Fixed here |
| UUIDs with dashes | 0 names | No. Not built, nothing to gain |
| Letters-only case differences (`Maple`, `maple`) | 4 groups that could be 2, 14 GPU-h | No. Left alone |
| Suffix words (`_train`, `_eval`, `_smoke`, a model or dataset name) | Most of the 2,562 one-job groups | No, and it should not be |

The last row is the real limit. Most one-job groups differ from their neighbours by a word, not a
number. Two tests of a prefix key show why it is not adopted:

- Key on the first two tokens: 2,490 groups, but it folds 2,454 families holding 13,215 GPU-h into
  461. Among the top 50 families, 16 have such siblings, and the siblings are things like
  pretrain, finetune, render and inference of one project. Those are different workloads.
- Key on the first token: 772 groups, folding 28,014 GPU-h. Far too coarse.

### Key decision

Adopt the trailing strip from old commit 3, and add one rule for hex ids. Reject the rest.

```
family(name) =
    name
      with every hex id replaced by "#"
      then every run of decimal digits replaced by "#"
      then trailing characters from the set  # _ - .  removed
    or "(num)" when nothing is left
```

A hex id is a whole alphanumeric token that is 7 or more characters long, uses only `0-9a-f`, and
has a letter somewhere after a digit. One regular expression, the same text in both languages. The
character before the id is group 1 and goes back in front of the `#`:

```
(^|[^0-9A-Za-z])(?=[0-9a-f]*[0-9][0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9A-Za-z])
```

- Why the guards. Seven characters is the length of a short git hash. "Whole token" keeps words with
  a digit inside from matching. "A letter after a digit" keeps `e250000` (an epoch count) and
  `abc1234` out of the rule; those still go through the digit rule. Lowercase only, because git,
  md5 and uuid tools print lowercase.
- Examples (made up): `eval_4c07d19a2be35f68` gives `eval`. `x_91c4e7a_y` gives `x_#_y`.
  `fit_e250000` gives `fit_e`. `deadbeef` stays `deadbeef` (no digit). `run_7` gives `run`. `123`
  gives `(num)`. `a.b-` gives `a.b`.
- Checked on the 6,745 distinct live names plus edge cases: the Python and the Node results are
  identical. 22 names change key against the commit-3 rule. Both merges it causes join only names
  that carry a hex id; no hex-named job was folded into a family without one.
- The gain in GPU-h is small (22 of 48,880). The reason to take it is the table: one person's 13
  one-job rows become one row, and the rule cannot merge two workloads that the digit rule keeps
  apart, because the word part of the name is untouched.

Rejected, with the reason:

- Decimal and scientific numbers as one `#`. Gain 20 GPU-h. It would merge `1B` with `1.5B` and
  `v1` with `v1.2`.
- Collapsing `#_#` to `#`. Gain under 1 GPU-h.
- Case folding and treating `-`, `_`, `.` as one separator. Gain 14 GPU-h and 0 GPU-h.
- Any prefix or suffix-word rule. It merges different workloads, see above.

The known cost of the digit rule stays: it merges model sizes and versions. The warning text on
the page must keep saying so, and gain one sentence on the trailing strip and hex ids. That text is
in `static/jobstats.html:129` and belongs to the UI work.

### Per-user

Without the user in the key there are 4,448 families, with it 4,470. Nine family keys are shared by
more than one user. Eight of them are generic names (shell, interpreter and wrapper defaults) with
25 GPU-h in total. One is a real collision: two users, 3,726 GPU-h, split 2,766 and 960. So
per-user off by default is safe for almost every row, and each group carries a `users` list so the
page can show when a row mixes people.

## Definitions

All values are per group and are computed by `aggregate`, in JS and in Python, so the parity tests
cover them. `rows` below means the group's started rows (`not_started` false). `ok` means rows with
`summary_state == "ok"`. A sum over no qualifying row is `null`, not 0, so the page shows a dash
instead of a false zero. Counts are always numbers.

Constants, exported from `jobstats-core.js` and defined directly above `aggregate` in
`jobstats_web.py`:

| Name | Value | Source |
|---|---|---|
| `LOW_TC_PCT` | `2` | `~/docs/jobstats/CONTEXT.md`, column table: TC "under 2% is none" |
| `LOW_DUTY_PCT` | `20` | Already in `jobstats_web.py:69` (jobstats' own line). JS exports the same number |
| `SHORT_JOB_S` | `60` | Matches the `JS1:Short` mark as observed live: 7,065 ended jobs under 60 s, 7,063 of them marked short, none at 60 s or over |
| `FAILED_STATES` | `["FAILED", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL"]` | Slurm states where the job did not do its work |

### `low_tc_gpu_hours`

Sum of `gpu_hours` over `ok` rows with `tc != null && tc < LOW_TC_PCT`. `null` when no `ok` row has
a `tc` value. The null guard matters in JS, where `null < 2` is true. Live total: 20,792 GPU-h,
51.1 % of summarized GPU-h. Low tensor-core use is normal for molecular dynamics and DFT codes, so
the page should present this as a fact about the workload, not as a fault.

### `inactive_gpu_hours` (estimated)

```
sum over ok rows with gpu_pct != null and n > 0 of
    elapsed_s / 3600 * n * (1 - clamp(gpu_pct, 0, 100) / 100)
where n = field_gpus.gpu_pct   (GPUs that reported a value; 0 when field_gpus is null)
```

`null` when no row qualifies. `gpu_pct` is the mean over the job's GPUs of the share of time a
kernel was running, so this is GPU-hours with nothing running. Limits to state on the page:

- It is an estimate from one average per GPU. It cannot say when the idle time was.
- It covers only jobs with a summary. In the live data that is 40,690 of 48,880 GPU-h. The existing
  `summarized_share` says how much of the group it covers.
- It equals the summarized GPU-h times (1 minus the group's GPU % mean), so it adds no new fact. It
  puts the same fact in hours, which is what ranking by waste needs.
- GPU % is time with any kernel, not how hard the GPU worked. A job at 98 % GPU and low SM counts
  as active here.

Live total: 14,503 GPU-h, 35.6 % of summarized GPU-h.

### `over_req_jobs`, `over_req_gpu_hours`

A job counts as over-requesting when it has a summary, `low_duty_gpus != null`,
`summary_gpus >= 2` and `0 < low_duty_gpus < summary_gpus`. That is: at least one of its GPUs
averaged under 20 % busy while at least one other did not.

- `over_req_jobs`: the number of such rows. Always a number.
- `over_req_gpu_hours`: sum of `elapsed_s / 3600 * low_duty_gpus` over them. `null` when no `ok`
  row has `low_duty_gpus`.

Jobs where every GPU is under 20 % are left out on purpose. That is an idle job, not too many GPUs,
and `inactive_gpu_hours` already counts it. Live: 638 over-requesting jobs with 527 GPU-h on their
low GPUs. Jobs with all GPUs low: 5,311 jobs, 4,566 GPU-h, 3,984 of them one-GPU jobs.

The page ranks by `over_req_gpu_hours`, not by `over_req_jobs`. There is no minimum run time, so short
jobs inflate the count: one GPU that starts late is enough. Live, 189 of the 638 jobs (30 %) ran under
10 minutes, and they hold 7 of the 527 GPU-h. Where the page shows the count, the hours stand next to it.

Limits: the row carries only the count of GPUs under 20 %, not per-GPU values, so the stricter
"under about 5 %" line from `CONTEXT.md` cannot be used without a server change outside this track.
The hours overlap with `inactive_gpu_hours`. Do not add the two.

### `short_jobs`

Number of rows with `end != null` and `elapsed_s < SHORT_JOB_S`. Running jobs are not counted.
It is taken from `elapsed_s`, not from `summary_state`, so it also works for jobs from before the
collector existed.

### `failed_jobs`, `failed_gpu_hours`

Rows whose first state word (`state.split(" ")[0]`) is in `FAILED_STATES`, and the sum of their
`gpu_hours`. Both are always numbers. Live: 4,245 FAILED (2,200 GPU-h) and 45 OUT_OF_MEMORY
(74 GPU-h). 2,692 of the failed jobs ended in under 30 s, so `short_jobs` and `failed_jobs` overlap.

`TIMEOUT` (228 jobs, 8,186 GPU-h) and `CANCELLED` (668 jobs, 5,594 GPU-h) are not failures here.
Training jobs often run to the time limit and resume from a checkpoint, and a cancel is the user's
choice. Both stay visible through the existing `jobStates` on the group.

### `share`

`g.agg.gpu_hours / totalGpuHours`, the group's part of all allocated GPU-h in the response before
search and filters. Set by `groupRows` when it is given a total, else `null`. When the response is
truncated the page marks the share, as the old spec says.

### Dropped or deferred

- `fp32_over_tc_gpu_hours` from old commit 5: not built now. It can be computed (live: 17,796
  GPU-h), but it is not on the agreed list, it overlaps the low-TC figure heavily, and the page has
  too many columns.
- GPU-hours of GPUs under 5 %: needs per-GPU values on the row. Not available.
- Idle time as a period ("idle for the last 3 hours"): the summary holds averages only.
- Nothing on the agreed list was dropped.

## Interface for the UI work

### `jobstats-core.js` exports

```js
familyKey(name)                         // -> string, the rule above
groupKey(row, mode, perUser)            // mode: "name" | "array" | "family"; perUser optional
groupRows(rows, mode, perUser, totalGpuHours)   // last two optional
totalGpuHours(rows)                     // -> number, sum of gpu_hours over started rows
scatterColors(points, mode, perUser)    // perUser optional
LOW_TC_PCT, LOW_DUTY_PCT, SHORT_JOB_S, FAILED_STATES, GROUP_SEP
```

- `groupKey` returns the plain key when `perUser` is falsy, exactly as today apart from the new
  family rule. When `perUser` is true it returns `row.user + GROUP_SEP + key`, with
  `GROUP_SEP = "\u001f"`. It is a string either way, so it still works as a `Map` key, in `st.open`
  and in `tr.dataset.key`.
- `groupRows(rows, mode)` with no further arguments gives today's groups in today's order, with the
  new fields added. `totalGpuHours`, when a finite number above 0, sets `g.share`.
- `totalGpuHours(rows)` is a plain sum. Call it once per data load on the unfiltered rows and pass
  the number in. It replaces the old spec's `C.aggregate(st.data.jobs).gpu_hours`, which sorts
  every metric of every row to get one sum.
- `scatterColors` legend entries gain `label` and `user` with the meaning below.

Each group `g` from `groupRows`:

| Field | Type | Meaning |
|---|---|---|
| `key` | string | Unique id of the group. Includes the user when `perUser` is on. Do not show it |
| `label` | string | The key without the user. A family that holds exactly one distinct name has that name instead. Show this |
| `user` | string or null | The user when `perUser` is on, else `null` |
| `users` | `[user, jobs][]` | Users in the group, most jobs first, then by name. One entry when `perUser` is on |
| `names` | `[name, jobs][]` | As today |
| `jobStates` | object | As today: first state word to count |
| `rows`, `gpuPctValues`, `agg` | | As today |
| `share` | number or null | See above |

New fields on `g.agg` (and on the result of `aggregate` anywhere it is called):

| Field | Type | Unit |
|---|---|---|
| `low_tc_gpu_hours` | number or null | GPU-h |
| `inactive_gpu_hours` | number or null | GPU-h |
| `over_req_jobs` | number | jobs |
| `over_req_gpu_hours` | number or null | GPU-h |
| `short_jobs` | number | jobs |
| `failed_jobs` | number | jobs |
| `failed_gpu_hours` | number | GPU-h |

Every existing `agg` field keeps its name, meaning and value.

### `jobstats_web.py`

```python
aggregate(rows)                              # same new fields, same names
group_key(row, mode, per_user=False)         # same rule; "\x1f" joins user and key
```

The family rule lives inside `group_key`; the compiled patterns and the constants sit directly
above the two functions. No other function in the module changes. `share`, `label`, `user` and
`users` are group-level and exist in JS only.

## Recommended table layout

The Groups table has 22 columns today. Proposal: 8 by default, the rest in the row that opens when
a group is clicked.

Default columns, in this order:

1. Group: `label`, with the number of distinct names when over 1.
2. User: the one name, or "N users" with the list in a tooltip.
3. Jobs: `agg.jobs`, with `failed_jobs` and `short_jobs` as small secondary text in the same cell
   when above 0 (for example "412 · 37 failed · 120 short").
4. GPU-h: `agg.gpu_hours`. Default sort, largest first.
5. Share: `share`.
6. GPU %: `agg.gpu_pct.mean`.
7. Inactive GPU-h: `agg.inactive_gpu_hours`.
8. TC: `agg.tc.mean`, marked when under `LOW_TC_PCT`.

Detail row:

- Waste: `low_tc_gpu_hours`, `over_req_jobs` with `over_req_gpu_hours`, `failed_gpu_hours`.
- Job states (`jobStates`), summarized share and coverage.
- The GPU % per job spread strip.
- SM, DRAM, OCC, FP32, INT, power, CPU efficiency, GPU and CPU memory peaks, FP16, FP64.
- Member names (`names`) and users (`users`).

Two more things that cut clutter and need no new core code:

- 3,371 of 4,470 families have under 1 GPU-h. Show the top groups and fold the rest into one
  "N smaller groups, X GPU-h" line that expands. The groups arrive sorted by GPU-h.
- All new figures sort well. Keep sorting on the default columns and on the waste figures.

## Tests (written first, seen failing, then the code)

Python, `tests/test_jobstats_web.py`:

- `test_group_keys` extended: `run_7` to `run`, `123` to `(num)`, `a.b-` to `a.b`, a hex id at the
  end and in the middle, `fit_e250000` to `fit_e`, `deadbeef` unchanged, an uppercase hex token
  going through the digit rule only. The existing expectation `sweep_lr#e#_s#` becomes
  `sweep_lr#e#_s`.
- `group_key(row, mode, per_user=True)` for the three modes; `per_user=False` equals the two-argument
  call.
- `aggregate` on hand-built rows, one test per new field: a row with `tc` null adds nothing to
  `low_tc_gpu_hours`; a group with no `ok` row gives `null` for the three nullable sums and 0 for
  the counts; `gpu_pct` of 0, 100 and out-of-range values in `inactive_gpu_hours`; a row with
  `field_gpus` null; one-GPU, all-low and part-low jobs for `over_req_*`; a running row and a
  59 s and 60 s row for `short_jobs`; `CANCELLED by 1001`, `TIMEOUT`, `FAILED` and `OUT_OF_MEMORY`
  for `failed_*`.

JS, `tests/test_jobstats_js.py`:

- The parity tests at `:122-141` already compare `g.agg` with `jw.aggregate` on random rows, so the
  new fields are covered once both sides have them. `random_rows` gains states other than
  completed, some `low_duty_gpus` above 0 and some elapsed values under 60 s if it lacks them.
- A parity run with `perUser` true against `jw.group_key(r, mode, True)`.
- `familyKey` against `jw.group_key` on a fixed list of made-up names, including non-ASCII digits.
- `test_group_order_and_members` (`:143-148`): the key `genmol_v#` becomes `genmol_v`.
- `groupRows(rows, mode)` and `groupRows(rows, mode, false)` give the same keys and order.
  A family with one distinct name has that name as its `label`, in `scatterColors` too.
  Two users sharing a name give one group and a two-entry `users` with `perUser` off, two groups
  with it on. `label`, `user`, `share` with and without a total, and a zero total.
- `scatterColors` with `perUser` on: legend `label` and `user`.

No real user names or job names in fixtures.

## Known limits

- The family key still splits one project into several rows when the names differ by a word.
- UUIDs with dashes and uppercase hex go through the digit rule only.
- A hex id whose letters all come before its digits is not folded. `abcd123` goes through the digit
  rule, so `eval_abcd123` gives `eval_abcd`. In a test with 200,000 random 7-character ids, 5.4 % were
  missed this way. No such name is in the live data. A looser rule would also take `e250000`.
- A 7-character token made only of `a-f` and digits, with a letter after a digit, is read as an id
  even when it is a word-like code. It becomes `#`, which loses that token from the label and
  nothing else.
- `inactive_gpu_hours` and `over_req_gpu_hours` say nothing about jobs without a summary.

## For the owner to decide

1. Take the hex id rule? Recommended yes. Small gain in hours, removes junk rows, no workload
   merge found.
2. Is `TIMEOUT` a failure? Proposed no. It holds 8,186 GPU-h in 30 days, so the answer moves the
   failed figure a lot.
3. Short means under 60 s (the collector's own cut). 300 s would count 13,341 jobs instead of
   7,065. Proposed 60.
4. A coarser "project" level above family (first one or two tokens of the name) as a third
   grouping choice later? It would join pretrain, finetune and inference rows of one project. Not
   built here because it merges different workloads.
5. The default column set above, and whether small groups fold into one line.

## As built

Built on 2026-12-25 on top of `1cbd373`, not committed at the time of writing. The definitions, the
constants and the family rule are as written above. Differences and additions:

- **Python helper.** The new figures sit in `_waste(rows, ok)`, a private function directly above
  `aggregate`. Only `aggregate` calls it. The text above says no function is added outside the two.
- **Trailing strip in Python** uses `rstrip("#_-.")`, not a regular expression with `$`. In Python
  `$` also matches before a last newline, in JS it does not.
- **`familyKey` remembers its results** (up to 50,000 names, then it starts over). The same names
  come back on every keystroke.
- **`groupRows` calls its fourth parameter `totalHours`** in the code, because `totalGpuHours` is
  also the name of the exported function. The position is unchanged.
- **`aggregate` in JS was made faster.** Each field is read once per row, and lists over 32 values
  are sorted in a typed array. On the live rows every field that existed before has exactly the same
  value as with the old code (447,589 numbers compared, grouped by name, by array and as a whole).
- **`NOTE_LIMITS.low_gpu_pct` and `gpuTable`** now use `LOW_DUTY_PCT`. The value is still 20.
- **`(num)` also covers names with no letters or digits** (`_-.`) and an empty name. It is shown
  only when the group holds several names or an empty one. Such names are rare.
- **No lookbehind in the regular expression.** The first build had one. Safari before 16.4 would have
  rejected the whole script.
- **`label` is the real name for a family with one distinct name.** The trailing strip had left no sign
  that a number was dropped: `ab-c8` alone was shown as `ab-c`. `key` is unchanged. An empty name shows
  `(num)`. The array grouping keeps the job id as its label. The scatter legend follows the same rule, but
  looks only at the jobs that are drawn, so its label can differ from the table's.

Checked against the 30 day live response described above:

| Check | Result |
|---|---|
| Python and JS family keys, and every `agg` field per group | Same, per-user off (4,448 groups) and on (4,470 groups) |
| Low TC, inactive, over-requested GPU-h | 20,792, 14,503, 527 |
| Over-requesting, short, failed jobs | 638, 7,065, 4,290 (2,274 GPU-h) |
| Sum of `share` over all groups | 1.0 |

Time in Node 18 on the headnode, 31,800 rows, median of 15 runs. This is the core only; drawing the
table is not in it.

| Call | Before | After |
|---|---|---|
| `aggregate(all rows)` (Jobs and Scatter views, each keystroke) | about 500 ms | about 60 ms |
| `filterRows` + `groupRows` family, no search | 142 ms | 103 ms |
| Same, search `a` (14,062 rows left) | 71 ms | 59 ms |
| Same, search `tr` (1,075 rows left) | 8 ms | 8 ms |
| `groupRows` name | 130 ms | 113 ms |
| `groupRows` array (19,856 groups) | 167 ms | 190 to 230 ms |
| `scatterColors` family | 15 ms | 6 ms |
| `totalGpuHours` | | under 1 ms |

The first call after a load is slower, 130 to 300 ms, before the engine has compiled the code. Array
grouping got slower because it makes many one-job groups, and each now carries more fields. The page
waits 150 ms after the last key before it redraws.

## For the UI

This is the final list. It replaces "Interface for the UI work" where the two differ.

```js
C.familyKey(name)                               // -> string
C.groupKey(row, mode, perUser)                  // -> string id; mode "name" | "array" | "family"
C.groupRows(rows, mode, perUser, totalHours)    // -> groups, most GPU-hours first
C.totalGpuHours(rows)                           // -> number; started rows only
C.scatterColors(points, mode, perUser)          // -> { colorOf(row), legend, other_groups }
C.aggregate(rows)                               // -> agg, fields below
C.LOW_TC_PCT       // 2
C.LOW_DUTY_PCT     // 20
C.SHORT_JOB_S      // 60
C.FAILED_STATES    // ["FAILED", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL"]
C.GROUP_SEP        // "\u001f"
```

`perUser` and `totalHours` are optional. Call `totalGpuHours` once per load on the unfiltered rows.

Group: `key` (id, do not show), `label` (show), `user` (string, or null when `perUser` is off),
`users` (`[user, jobs][]`), `names` (`[name, jobs][]`), `jobStates`, `rows`, `gpuPctValues`
(ascending), `agg`, `share` (0 to 1, or null).

Legend entry: `key`, `label`, `user`, `gpu_hours`, `color`.

`agg`, new:

| Field | Type |
|---|---|
| `low_tc_gpu_hours`, `inactive_gpu_hours`, `over_req_gpu_hours` | GPU-h, or null when no job can answer. Show a dash |
| `over_req_jobs`, `short_jobs`, `failed_jobs` | number of jobs |
| `failed_gpu_hours` | GPU-h, always a number |

`agg`, unchanged: `jobs`, `states`, `gpu_hours`, `summarized_gpu_hours`, `summarized_share`,
`coverage`, `fp16_seen`, `fp64_seen`; `{mean, spread}` for `gpu_pct`, `sm`, `tc`, `dram`, `occ`,
`fp32`, `int`, `power_w`, `cpu_eff`; `{median, max}` or null for `cpu_mem_peak_pct`,
`gpu_mem_peak_pct`.

The page still has to:

1. Raise the `?v=` of `jobstats-core.js` in `static/jobstats.html`, and the version the asset test
   expects. Without it a browser can keep the old core.
2. Show `label`, not `key`, in the table (`groupCells`) and in the scatter legend. With `perUser`
   off they are the same, so nothing is wrong until the option is added.
3. Add one sentence to the family warning: hex ids count as numbers, and a number at the end of
   the name is dropped.
4. Not add the waste figures together. A job can be in several of them.
5. Draw fewer rows. Building thousands of table rows is outside the times above. Folding the small
   groups helps.
