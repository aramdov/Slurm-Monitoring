# Jobstats explorer redesign

## Goal

Show the jobs, the cost of each group and the share of work covered by summaries.
Keep frequent actions in view and put less common choices one click away.
Keep existing links, calculations, selection rules and loading behavior.

## Layout

The shared cluster header keeps its navigation and build stamp.
A fixed slot holds the sacct time and the age of a stale response.
Underlined view tabs sit on the left and counts sit on the right.
The summarized percentage opens Details in all three views.
Escape and Done return focus to the current opener, even after a redraw.
Clicking the backdrop closes the drawer only in browsers that support `closedby`.
Search, range, Filters, Columns and Reload share a 36 px row on desktop.
Custom dates, active filters and view controls follow it.
Removing a chip focuses the next chip, or the previous chip at the end.
Removing the only chip returns focus to Filters.
Compare picks and any server message appear before results.
Truncation is an amber warning. Request errors stay red.
An empty frame stays hidden while waiting for a new range or after a failed load.

The page uses the dashboard palette with lighter labels and control borders.
Desktop rows are 32 px high. Text is neutral for completed and running jobs.
Failed states use red and warning states use amber.
Duty is a number and a teal bar. Below 20% the bar turns amber.
A dash aligns with the duty number and explains the missing measurement on hover.
Native controls use the dark color scheme on this page.

## Where each control went

| Previous control or output | Location and behavior |
| --- | --- |
| Cluster title, page links and build stamp | Same header and footer |
| Last updated | Header slot shows sacct time and any refresh failure |
| Jobs, Groups and Scatter | Underlined tabs above search |
| Jobs shown, GPU-h and summarized share | Right of the tabs. Click the share for Details |
| Range counts and jobs filtered out | First block of Details |
| Visible totals | Jobs header and second block of Details, across all matches |
| How the numbers are computed | Third block of Details, including overlap and coverage |
| Search and examples | Search stays visible with a short token hint |
| Range buttons | Beside search, still one click |
| From, To and Apply | Below the toolbar for a custom interval in local time |
| Reload | Circular arrow at the end of the toolbar |
| GPU count and minimum GPU-h | Filters drawer |
| Metric, below and at least | Filters drawer, each bound beside its label |
| Token buttons, wildcard and OR help | Filters drawer |
| Reset | Reset explorer in Filters. Keeps picks and column choices |
| Sort arrows | Table headings on desktop and sort menus on phones |
| Job checkboxes and links | Same rows in Jobs and expanded groups |
| Group by | Same position below search in Groups and Scatter |
| Family warning | Muted note below grouping |
| Group arrow and names | Toggle the row with click, Enter or Space |
| Group measures and member list | Columns drawer and expanded group |
| Show more | After the results, in steps of 300 jobs or 100 groups |
| Axis presets and X and Y | Visible in Scatter |
| Dot size and split | Plot options beside the axes |
| Plotted and omitted work | Excluded share stays visible. Exclusions lists the reasons |
| Scatter legend and inspection | Legend beside a single wide plot and below narrow or split plots. Hover and click stay |
| Selection, Compare and Clear | Strip above results. Phone shows the count and both actions |
| Comparison resolution, aggregation and Draw | Above the comparison table |
| Comparison chart explanations | Mean and band described once above the charts |
| Job and comparison back links | Return to all jobs or the originating comparison |
| Job metadata, command and Copy | Grid under the job title with command below |
| Job notes, GPU and CPU tables | Below the grid. More columns still expands GPU details |
| Time series controls, chips and plots | After devices. Time series ↓ jumps there without fetching |

## Columns and groups

Jobs starts with Compare, Job ID, Name, User, State, End, Elapsed, GPUs, GPU-h, GPU % and SM.
Compare and Job ID stay fixed. Compare requires time series support.
The picker also offers Node, TC, DRAM, GPU mem peak, CPU eff, CPU mem peak, Power W and Summary.
Name takes the space left by the other fields.

Groups starts with Group, User, Jobs, GPU-h, Share, GPU %, Inactive GPU-h and TC.
Group and User stay fixed. Low TC values are amber with a dotted underline.
`gsort=users` sorts by the name of the user with the most jobs in each group.
Equal job counts favor the first name alphabetically.
Selecting User starts ascending. A link without `gdir` sorts descending.
Equal names sort by GPU-h descending, then job count descending, then group key ascending.
Jobs includes nonzero failed and short counts unless picked separately.
The picker includes failed and short counts, failed hours and low TC hours.
Over-requesting hours and job count share one column. Sort uses hours.
Other options include job states, summarized share, spread, SM, DRAM, OCC, FP32 and INT.
Power, CPU efficiency, memory peaks, FP16, FP64 and coverage are available too.

Name family is the default (owner decision, 2026-12-25); links without `by` now open on it, and `by=name` gives exact names. Per user splits groups and scatter colors by owner.
The group key identifies the row. The label supplies its text.
Family grouping can merge sizes and versions. Inspect the names when in doubt.
Only family groups sorted by descending GPU-h fold the tail.
At least two groups must each have less than one GPU-h. Zero counts.
The fold button shows the count and hours. It keeps focus when opening and closing.
Share divides by started GPU-hours in the loaded response before local filters.
A star and tooltip mark a truncated response. The range warning stays visible.
An open row lists waste measures, states, summary coverage, spread and hidden means.
Users, names and the newest 200 members follow. Waste measures overlap.
Long user and name lists scroll separately after five lines.

## Scrolling and phones

The document scrolls. The table heading and totals stick together at the viewport top.
After rendering and on resize, compare the table width with the space in its box.
Only an overflowing explorer table gets the js-wide class and a 72vh height cap.
Its heading and totals then stick inside that box. The wheel keeps its native behavior.
The member box uses inline size containment and scrolls sideways.
In a wide table an open row is as wide as the box and stays in place during a sideways scroll.
Device and comparison tables also allow local horizontal scrolling.
Wide tables reserve about 34 characters for a name or group label.
Comparison tables keep that minimum even on a phone. Member tables keep it at 1150 px and below.
Above that they reserve 28 characters and use tighter cells, so all columns fit at 1440 px.
At 760 px and below CSS arranges the same table cells as lists with data-label captions.
GPU % numbers and dashes align left under the caption. Long search hints end in an ellipsis.
Range buttons share a row with Filters and Columns, independent of the Jobs sort menu.
Default groups have a heading and two rows of values. The heading keeps 15 characters for the user. Highlights fill the whole entry.
Phone users find totals in Details. Split plots and job charts stack below 901 px.

## Links and storage

Explorer links retain range, from, to, q, gpus, mingh, metric, below and above.
They retain view, by, sort, dir, gsort, gdir, x, y, size and split.
The only new parameter is per=1. Omission keeps owners together.
Job links use job and submit. Comparison links use compare, step and agg.
Drawers and folds create no history entries. Folds are local to this page.
The localStorage keys are jobstats.columns.jobs and jobstats.columns.groups.
Each holds a JSON array of selected column keys. Mixed lists keep their known keys.
A nonempty list with no known keys falls back to defaults.
An empty list keeps just fixed columns and the active sort field.
Blocked reads or malformed values use defaults. Failed writes leave the page usable.
A sort field stays visible while active without changing the saved choice.
Restore defaults resets the current picker and its sort.

## Tests and limits

Page tests use the existing Node stub with storage and drawer click helpers.
They check defaults, saved choices, bad stores, temporary sort fields and chip removal.
Group checks cover identity, labels, expansion, folds, share and job counts.
Tests cover mixed-user sorting and focus after closing drawers, removing chips and toggling smaller groups.
Loading and error checks distinguish missing results from truncated results.
The stale text and Reload checks protect the server refresh contract.
Version checks now cover seven assets including the new UI script.
Range diagnostics are checked in Details since they moved out of the count line.
Scatter reason tests read the disclosure. The summary test still checks omitted hours.
The peak explanation test reads the comparison page because the note is shared.

A 30,000-row test counts grouping calls, range sums and rendered cells.
The range sum runs once per load. Search still waits 150 ms after input.
Groups reuses group totals and calculates combined metrics only when Details needs them.
The stub cannot check sticky positioning, touch targets or browser paint time.
A truncated response cannot describe jobs beyond the server limit.
Reload alone requests fresh data. There is no polling or browser response cache.

## As built (2026-12-25)

Code: `static/jobstats.html`, `jobstats.css`, `jobstats.js`, `jobstats-ui.js`, with small changes in
`jobstats-scatter.js` and `jobstats-compare.js`. Tests: `JsRedesignTests` in `tests/test_jobstats_js.py` (27).
The asset version is `m10-ui`. The sections above describe the page as it stands.

Two reviews of the built page led to these changes:

1. **Drawers close on Back and Forward.** An open drawer used to stay open over a job or comparison page.
   The page then ignored clicks until Escape.
2. **Plot options** closes on Escape and on a press outside it. Escape returns focus to its button.
3. **The sacct time shows only with its rows.** It clears when a new range or GPU filter needs other data,
   and stays empty if that load fails. A failed Reload keeps both the rows and the time.
4. **Going back to a range that is still in memory** shows its rows at once while the refresh runs.
   Before, an empty frame could appear.
5. **The stale text** stays on one line above 900 px. It grows to the left and does not move the page links.
   Below that it wraps.
6. **Phone groups** show the user on one line, up to 15 characters. The group name gives up the space.
7. **Open rows in a wide Groups table** and the member table width, as described under "Scrolling and phones".
8. **Details** writes all counts with thousands separators.

Left for the owner: the page links are lighter here than on the Usage page, sit about 30 px further left
than before, and are taller on phones. The lighter color reads better on the dark header. Changing the
shared `style.css` for every page is a separate decision.
