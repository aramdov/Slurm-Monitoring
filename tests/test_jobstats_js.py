"""Checks static/jobstats-core.js (Groups and Explorer logic) against jobstats_web.

Runs the JS module under Node. Skipped when Node is not installed (the production host has none);
set JOBSTATS_NODE to a node binary to run it elsewhere.
"""
import json
import math
import os
import random
import shutil
import subprocess
import unittest
from pathlib import Path

from test_jobstats_web import encode, fixture_line, row_from, sacct_line, FAMILY_KEYS, FIXTURES  # noqa: F401

import jobstats_web as jw

NODE = os.environ.get("JOBSTATS_NODE") or shutil.which("node")
STATIC = Path(__file__).resolve().parent.parent / "static"
NOW_S = 1800000000


# Just enough DOM for jobstats-charts.js under Node: elements record attributes, children and listeners.
STUB_DOM = (
    "function mk(tag){const e={tag,attrs:{},children:[],style:{},listeners:{},textContent:'',"
    "classList:{set:new Set(),add(c){this.set.add(c)},toggle(c,on){on?this.set.add(c):this.set.delete(c)}},"
    "setAttribute(k,v){this.attrs[k]=String(v)},getAttribute(k){return this.attrs[k]},"
    "append(...k){this.children.push(...k)},replaceChildren(...k){this.children=k},"
    "addEventListener(t,f){(this.listeners[t]=this.listeners[t]||[]).push(f)}};"
    "Object.defineProperty(e,'className',{set(v){this.classList.set=new Set(v.split(' '))},"
    "get(){return [...this.classList.set].join(' ')}});return e}"
    "global.document={createElement:mk,createElementNS:(ns,t)=>mk(t)};global.self=global;"
)


def run_js(body, data):
    """Run `body` with `core` (jobstats-core.js), `tele` (gpu-telemetry.js) and `data` in scope."""
    script = (
        "const core = require(%s); const tele = require(%s);"
        "const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "const out = (function () { %s })();"
        "process.stdout.write(JSON.stringify(out));"
    ) % (json.dumps(str(STATIC / "jobstats-core.js")), json.dumps(str(STATIC / "gpu-telemetry.js")), body)
    proc = subprocess.run([NODE, "-e", script], input=json.dumps(data), capture_output=True,
                          text=True, timeout=30)
    if proc.returncode:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout)


def gpu_payload(rng, gpus):
    """Random but valid JS1 payload: some GPUs lack some fields, like real data."""
    node = {"cpus": rng.choice([4, 8, 16]), "total_time": rng.uniform(10, 5000),
            "used_memory": rng.uniform(1, 50), "total_memory": 100}
    fields = {
        "gpu_utilization": lambda: rng.uniform(0, 100),
        "sm_util_percent_avg": lambda: rng.uniform(0, 1),
        "any_tensor_util_percent_avg": lambda: rng.uniform(0, 0.5),
        "dram_bw_util_percent_avg": lambda: rng.uniform(0, 1),
        "sm_occupancy_percent_avg": lambda: rng.uniform(0, 1),
        "fp32_util_percent_avg": lambda: rng.uniform(0, 0.2),
        "integer_util_avg": lambda: rng.uniform(0, 0.4),
        "power_usage_milliwatts_avg": lambda: rng.uniform(1e5, 9e5),
        "gpu_used_memory": lambda: rng.uniform(1e9, 1.8e11),
        "fp16_util_percent_max": lambda: rng.choice([0, 0, 0.01]),
        "fp64_util_percent_max": lambda: rng.choice([0, 0.003]),
    }
    for name, gen in fields.items():
        vals = {str(g): gen() for g in range(gpus) if rng.random() > 0.15}
        if vals:
            node[name] = vals
    node["gpu_total_memory"] = {str(g): 192265846784 for g in range(gpus)}
    return {"gpus": gpus, "total_time": 100, "nodes": {"b200-8d": node}}


def random_rows(seed=7, n=120):
    rng = random.Random(seed)
    names = ["train-7b-s1", "train-7b-s2", "train-13b-s1", "eval", "genmol_v2", "genmol_v10",
             "train\u0661\u0662", "train\u0663",   # Arabic-Indic digits: Python's \\d matches them
             "eval_4c07d19a2be35f68", "eval_91c4e7a", "x_91c4e7a_y"]
    more = random.Random(seed + 1)
    rows = []
    for i in range(n):
        gpus = rng.choice([0, 1, 1, 2, 8])
        elapsed = rng.randint(1, 40000)
        kind = rng.random()
        if kind < 0.55:
            payload = gpu_payload(rng, gpus) if gpus else FIXTURES["cpuonly"]["payload"]
            if gpus and more.random() < 0.3:   # hardly any tensor work
                payload["nodes"]["b200-8d"]["any_tensor_util_percent_avg"] = {"0": more.uniform(0, 0.03)}
            comment = encode(payload)
        elif kind < 0.65:
            comment = "JS1:Short"
        elif kind < 0.7:
            comment = "JS1:None"
        else:
            comment = ""
        if more.random() < 0.2:
            elapsed = more.randint(0, 70)
        array = rng.random() < 0.4
        raw = str(5000 + i)
        jobid = "%d_%d" % (4000 + i % 5, i) if array else raw
        kw = dict(jobid=jobid, jobid_raw=raw, name=rng.choice(names), elapsed=str(elapsed),
                  tres="cpu=8" + (",gres/gpu=%d" % gpus if gpus else ""), comment=comment,
                  submit=str(1793000000 + i), start=str(1793000100 + i), end=str(1793000100 + i + elapsed),
                  user=more.choice(["alice", "bob"]),
                  state=more.choice(["COMPLETED", "COMPLETED", "FAILED", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL",
                                     "TIMEOUT", "CANCELLED by 1001"]))
        if not comment and more.random() < 0.3:
            kw.update(state="RUNNING", end="Unknown")
        if rng.random() < 0.05:   # never started
            kw.update(state="CANCELLED by 1001", start="Unknown", elapsed="0", nodes="None assigned")
        rows.append(row_from(sacct_line(**kw), NOW_S)[0])
    for name in FIXTURES:
        rows.append(row_from(fixture_line(name), NOW_S)[0])
    return rows


def assert_close(test, a, b, path="$"):
    if isinstance(a, float) or isinstance(b, float):
        test.assertIsNotNone(a, path)
        test.assertIsNotNone(b, path)
        test.assertTrue(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9), "%s: %r != %r" % (path, a, b))
    elif isinstance(a, dict) and isinstance(b, dict):
        test.assertEqual(sorted(a), sorted(b), path)
        for k in a:
            assert_close(test, a[k], b[k], "%s.%s" % (path, k))
    else:
        test.assertEqual(a, b, path)


@unittest.skipUnless(NODE, "node not installed")
class JsAggregateParityTests(unittest.TestCase):
    def test_group_aggregates_match_python(self):
        rows = random_rows()
        self.assertGreater(sum(r["summary_state"] == "ok" for r in rows), 40)
        for mode in ("name", "array", "family"):
            for per_user in (False, True):
                groups = {}
                for r in rows:
                    if not r["not_started"]:
                        groups.setdefault(jw.group_key(r, mode, per_user), []).append(r)
                expected = {k: jw.aggregate(v) for k, v in groups.items()}
                got = run_js("return core.groupRows(data, %s, %s).map(g => [g.key, g.agg]);" %
                             (json.dumps(mode), json.dumps(per_user)), rows)
                self.assertEqual(len(got), len(expected), mode)
                got = dict((k, v) for k, v in got)
                self.assertEqual(sorted(got), sorted(expected), mode)
                for k in expected:
                    assert_close(self, got[k], expected[k], "%s[%s]" % (mode, k))

    def test_whole_set_aggregate_matches_python(self):
        rows = random_rows(seed=11)
        expected = jw.aggregate(rows)
        for key in ("low_tc_gpu_hours", "inactive_gpu_hours", "over_req_jobs", "over_req_gpu_hours", "short_jobs",
                    "failed_jobs", "failed_gpu_hours"):
            self.assertGreater(expected[key], 0, key)      # the random rows exercise every waste figure
        assert_close(self, run_js("return core.aggregate(data);", rows), expected)

    def test_aggregate_edges_match_python(self):
        rows = random_rows(seed=11)
        ok = next(r for r in rows if r["summary_state"] == "ok" and r["alloc_gpus"] == 8 and r["gpu_pct"] is not None)
        cases = [[]]
        for kw in ({"gpu_pct": 130.0}, {"gpu_pct": -5.0}, {"gpu_pct": None}, {"field_gpus": None}, {"tc": None},
                   {"tc": 2}, {"low_duty_gpus": None}, {"low_duty_gpus": 8}, {"low_duty_gpus": 7}, {"summary_gpus": 1}):
            cases.append([dict(ok, **kw)])
        got = run_js("return data.map(core.aggregate);", cases)
        for rows_in, out in zip(cases, got):
            assert_close(self, out, jw.aggregate(rows_in))

    def test_constants_match_python(self):
        got = run_js("return [core.LOW_TC_PCT, core.LOW_DUTY_PCT, core.SHORT_JOB_S, core.FAILED_STATES,"
                     " core.GROUP_SEP, core.NOTE_LIMITS.low_gpu_pct];", None)
        self.assertEqual(got, [jw.LOW_TC_PCT, jw.LOW_DUTY_PCT, jw.SHORT_JOB_S, list(jw.FAILED_STATES),
                               "\x1f", jw.LOW_DUTY_PCT])

    def test_family_key(self):
        got = run_js("return data.map(core.familyKey);", list(FAMILY_KEYS))
        self.assertEqual(dict(zip(FAMILY_KEYS, got)), FAMILY_KEYS)

    def test_group_order_and_members(self):
        rows = random_rows()
        got = run_js("return core.groupRows(data, 'family').map(g => [g.key, g.agg.gpu_hours, g.names]);", rows)
        hours = [h for _, h, _ in got]
        self.assertEqual(hours, sorted(hours, reverse=True))
        fam = dict((k, n) for k, _, n in got)
        self.assertEqual(sorted(n for n, _ in fam["genmol_v"]), ["genmol_v10", "genmol_v2"])

    def test_group_arguments_are_optional(self):
        rows = random_rows()
        same = run_js("return ['name', 'array', 'family'].map(m => ["
                      "core.groupRows(data, m), core.groupRows(data, m, false)]);", rows)
        for two, three in same:
            self.assertEqual(two, three)
            self.assertTrue(all(g["share"] is None and g["user"] is None for g in two))
        for mode, (two, _) in zip(("name", "array", "family"), same):
            for g in two:
                one_name = mode == "family" and len(g["names"]) == 1
                self.assertEqual(g["label"], g["names"][0][0] if one_name else g["key"])

    def test_label_of_a_one_name_family_is_the_name(self):
        rows = [sc_row(str(i), name=n, user=u, state="COMPLETED", elapsed_s=3600, gpu_hours=h, array_job="77")
                for i, (n, u, h) in enumerate([("ab-c8", "alice", 9), ("ab-c8", "bob", 8), ("run_1", "alice", 4),
                                               ("run_2", "bob", 2), ("123", "bob", 1), ("", "bob", 0.5)])]
        body = "return core.groupRows(data, %s, %s).map(g => [g.key, g.label]);"
        self.assertEqual(run_js(body % ("'family'", "false"), rows),
                         [["ab-c", "ab-c8"], ["run", "run"], ["(num)", "(num)"]])          # "123" and "" are two names
        self.assertEqual(run_js(body % ("'family'", "true"), rows),
                         [["alice\x1fab-c", "ab-c8"], ["bob\x1fab-c", "ab-c8"], ["alice\x1frun", "run_1"],
                          ["bob\x1frun", "run_2"], ["bob\x1f(num)", "(num)"]])
        self.assertEqual(run_js(body % ("'family'", "false"), rows[4:5]), [["(num)", "123"]])
        self.assertEqual(run_js(body % ("'family'", "false"), rows[5:]), [["(num)", "(num)"]])   # no empty label
        self.assertEqual(run_js(body % ("'array'", "false"), rows[:2]), [["77", "77"]])       # array view shows the id
        legend = run_js("return [false, true].map(u => core.scatterColors(data, 'family', u)"
                        ".legend.map(e => [e.key, e.label]));", rows[:4])
        self.assertEqual(legend, [[["ab-c", "ab-c8"], ["run", "run"]],
                                  [["alice\x1fab-c", "ab-c8"], ["bob\x1fab-c", "ab-c8"], ["alice\x1frun", "run_1"],
                                   ["bob\x1frun", "run_2"]]])

    def test_no_lookbehind_in_the_page_scripts(self):
        # a browser without lookbehind rejects the whole file (Safari before 16.4)
        for path in STATIC.glob("jobstats*.js"):
            self.assertNotRegex(path.read_text(), r"\(\?<[=!]", path.name)

    def test_groups_per_user(self):
        rows = [sc_row(str(i), name=n, user=u, state="COMPLETED", elapsed_s=3600, gpu_hours=h)
                for i, (n, u, h) in enumerate([("run_1", "bob", 1), ("run_2", "alice", 2), ("run_3", "alice", 5),
                                               ("eval", "carol", 1), ("eval", "bob", 1)])]
        pick = "g => [g.key, g.label, g.user, g.users, g.rows.length, g.share]"
        got = run_js("return core.groupRows(data, 'family').map(%s);" % pick, rows)
        self.assertEqual(got, [["run", "run", None, [["alice", 2], ["bob", 1]], 3, None],
                               ["eval", "eval", None, [["bob", 1], ["carol", 1]], 2, None]])   # ties by name
        got = run_js("return core.groupRows(data, 'family', true, core.totalGpuHours(data)).map(%s);" % pick, rows)
        self.assertEqual(got, [["alice\x1frun", "run", "alice", [["alice", 2]], 2, 0.7],
                               ["bob\x1feval", "eval", "bob", [["bob", 1]], 1, 0.1],
                               ["bob\x1frun", "run_1", "bob", [["bob", 1]], 1, 0.1],
                               ["carol\x1feval", "eval", "carol", [["carol", 1]], 1, 0.1]])

    def test_share_needs_a_total(self):
        rows = [sc_row("1", user="bob", state="COMPLETED", elapsed_s=3600, gpu_hours=3)]
        got = run_js("return [6, 0, -1, null, NaN, Infinity, undefined]"
                     ".map(t => core.groupRows(data, 'name', false, t)[0].share);", rows)
        self.assertEqual(got, [0.5] + [None] * 6)

    def test_total_gpu_hours(self):
        rows = random_rows()
        total, empty = run_js("return [core.totalGpuHours(data), core.totalGpuHours([])];", rows)
        self.assertAlmostEqual(total, jw.aggregate(rows)["gpu_hours"])
        self.assertEqual(empty, 0)
        self.assertEqual(run_js("return core.totalGpuHours(data);",
                                [sc_row("1", gpu_hours=2), sc_row("2", gpu_hours=9, not_started=True)]), 2)

    def test_spread_needs_three_values(self):
        got = run_js("return [core.spread([1, 2]), core.spread([3, 1, 2]), core.percentile([0, 10], 0.25)];", None)
        self.assertEqual(got, [None, {"p10": 1.2, "median": 2, "p90": 2.8}, 2.5])


def explorer_rows():
    def r(**kw):
        return row_from(sacct_line(**kw), NOW_S)[0]
    return [
        r(jobid="3337", user="bob", name="Bind_Eval", nodes="b200-8c", tres="cpu=8"),
        r(jobid="2645_0", jobid_raw="2645", name="genmol-s1", nodes="b200-8"),
        r(jobid="2645_1", jobid_raw="2647", user="bobby", name="genmol-s1", nodes="b200-8b", state="FAILED"),
        r(jobid="26450", name="other", nodes="b200-8d", state="TIMEOUT",
          tres="cpu=64,gres/gpu=8", elapsed="36000", comment=encode(FIXTURES["gpu8"]["payload"])),
        r(jobid="4001", name="gone", state="CANCELLED by 1001", start="Unknown", elapsed="0",
          nodes="None assigned"),
        # ended after the hook went live, ran, no summary -> "not written"
        r(jobid="4002", name="late", submit="1793400000", start="1793400100", end="1793403700"),
        # ended before the hook went live
        r(jobid="4003", name="early", submit="1793200000", start="1793200100", end="1793203700"),
        r(jobid="4004", name="ok1", comment=encode(FIXTURES["gpu1"]["payload"])),
    ]


@unittest.skipUnless(NODE, "node not installed")
class JsExplorerTests(unittest.TestCase):
    def ids(self, query, filters=None, now=NOW_S):
        body = "return core.filterRows(data, %s, %s, %d).map(r => r.jobid);" % (
            json.dumps(query), json.dumps(filters or {}), now)
        return run_js(body, explorer_rows())

    def test_jobs_query(self):
        body = ("return [core.GPU_ONLY_FILTERS, ['all', '0', '1', '2-7', '8+', 'bogus', undefined]"
                ".map(s => core.jobsQuery(1000.7, 2000.2, s))];")
        filters, urls = run_js(body, None)
        self.assertEqual(filters, ["1", "2-7", "8+"])
        base = "api/jobstats/jobs?from=1000&to=2000"
        self.assertEqual(urls, [base, base, base + "&gpus=1", base + "&gpus=1", base + "&gpus=1", base, base])

    def test_free_text_and_tokens(self):
        started = ["3337", "2645_0", "2645_1", "26450", "4002", "4003", "4004"]
        cases = {
            "": started,
            "GENMOL": ["2645_0", "2645_1"],
            "gen s1": ["2645_0", "2645_1"],
            "id:3337": ["3337"],
            "id:2645_*": ["2645_0", "2645_1"],
            "id:2645": ["2645_0"],          # exact JobID or JobIDRaw, not a prefix
            "id:2647": ["2645_1"],
            "node:b200-8": ["2645_0"],      # exact node, so b200-8b and b200-8c do not match
            "node:b200-8c": ["3337", "4002", "4003", "4004"],
            "node:b200-8?": [],             # only * is a wildcard
            "node:b200-8* gen": ["2645_0", "2645_1"],
            "user:bob": ["3337"],           # exact user, so bobby does not match
            "user:BOB*": ["3337", "2645_1"],
            "user:bob user:alice gen": ["2645_0"],  # users OR, then AND with name text
            "state:failed": ["2645_1"],
            "state:failed state:timeout": ["2645_1", "26450"],
            "state:cancelled": ["4001"],    # a state: token shows never-started rows
            "summary:unwritten": ["4002"],
            "summary:ok": ["26450", "4004"],
            "foo:bar": [],                  # unknown token kinds are plain name text
            "id:": started,                 # empty token is ignored
        }
        for q, want in cases.items():
            self.assertEqual(sorted(self.ids(q)), sorted(want), q)

    def test_filters(self):
        self.assertEqual(self.ids("", {"gpus": "0"}), ["3337"])
        self.assertEqual(self.ids("", {"gpus": "8+"}), ["26450"])
        self.assertEqual(self.ids("", {"minGpuHours": 10}), ["26450"])
        # GPU % filters drop rows without a value instead of treating them as 0
        self.assertEqual(self.ids("", {"below": 100}), ["26450", "4004"])
        self.assertEqual(sorted(self.ids("", {"above": 0})), ["26450", "4004"])

    def test_metric_filter(self):
        rows = [{"jobid": j, "jobid_raw": j, "name": "x", "state": "COMPLETED", "nodes": ["n"], "not_started": False,
                 "alloc_gpus": 1, "gpu_hours": 1, "summary_state": "ok", "gpu_pct": g, "sm": sm, "power_w": pw,
                 "cpu_eff": ce}
                for j, g, sm, pw, ce in [("1", 90, 10, 650, 5), ("2", 10, 60, 200, 50), ("3", 50, None, None, None)]]
        def ids(f):
            return run_js("return core.filterRows(data, '', %s, %d).map(r => r.jobid);" % (json.dumps(f), NOW_S), rows)
        self.assertEqual(ids({"below": 50}), ["2"])                         # default metric is GPU %
        self.assertEqual(ids({"metric": "sm", "below": 50}), ["1"])         # null SM never matches
        self.assertEqual(ids({"metric": "sm", "above": 0}), ["1", "2"])
        self.assertEqual(ids({"metric": "sm", "above": 10, "below": 60}), ["1"])
        self.assertEqual(ids({"metric": "power_w", "above": 400}), ["1"])   # not capped at 100
        self.assertEqual(ids({"metric": "cpu_eff", "below": 20}), ["1"])
        self.assertEqual(ids({"metric": "jobid", "below": 50}), ["2"])      # unknown metric falls back to GPU %
        self.assertEqual(ids({"metric": "sm"}), ["1", "2", "3"])           # no bounds, no filter

    def test_filter_metrics_are_row_fields(self):
        metrics = run_js("return core.FILTER_METRICS;", None)
        self.assertEqual(metrics[0]["key"], "gpu_pct")
        row = row_from(fixture_line("2920"), NOW_S)[0] if "2920" in FIXTURES else \
            row_from(fixture_line(next(iter(FIXTURES))), NOW_S)[0]
        for m in metrics:
            self.assertIn(m["key"], row, m["key"])
            self.assertTrue(m["label"])
            self.assertIn(m["max"], (100, None), m["key"])

    def test_unwritten_label_needs_grace_period(self):
        end = 1793403700
        body = ("const r = data.find(x => x.jobid === '4002');"
                "return [core.summaryLabel(r, %d).text, core.summaryLabel(r, %d).text];" % (end + 599, end + 601))
        self.assertEqual(run_js(body, explorer_rows()), ["—", "not written"])

    def test_sort_puts_missing_last_and_running_first(self):
        body = ("const rows = data.concat([Object.assign({}, data[0], {jobid: 'run', jobid_raw: '9999', end: null})]);"
                "return [core.sortRows(rows, 'end', 'desc').map(r => r.jobid)[0],"
                "        core.sortRows(rows, 'gpu_pct', 'asc').map(r => r.gpu_pct).slice(-1)[0],"
                "        core.sortRows(rows, 'gpu_pct', 'desc').map(r => r.gpu_pct).slice(-1)[0],"
                "        core.sortRows(rows, 'jobid', 'asc').map(r => r.jobid).slice(0, 3)];")
        first, last_asc, last_desc, by_id = run_js(body, explorer_rows())
        self.assertEqual(first, "run")
        self.assertIsNone(last_asc)
        self.assertIsNone(last_desc)
        self.assertEqual(by_id, ["2645_0", "2645_1", "3337"])

    def test_sort_large_array_task_ids(self):
        rows = [row_from(sacct_line(jobid=j, jobid_raw=raw), NOW_S)[0]
                for j, raw in (("101_0", "201"), ("100_1000000", "200"), ("100_2", "202"), ("100", "100"))]
        got = run_js("return core.sortRows(data, 'jobid', 'asc').map(r => r.jobid);", rows)
        self.assertEqual(got, ["100", "100_2", "100_1000000", "101_0"])

    def test_gpu_colour_matches_dashboard(self):
        body = ("const v = [null, NaN, -1, 0, 19.99, 20, 39.9, 40, 59.9, 60, 79.9, 80, 100, 120];"
                "return v.map(x => [core.gpuColor(x), tele.color(x)]);")
        for mine, dash in run_js(body, None):
            self.assertEqual(mine, dash)

    def test_formatters(self):
        body = ("return [core.fmtElapsed(90061), core.fmtElapsed(59), core.fmtGB(192265846784),"
                "        core.fmtPct(null), core.fmtGpuHours(1234.56)];")
        self.assertEqual(run_js(body, None), ["1-01:01:01", "00:00:59", "179.1 GB", "—", "1,234.6"])


def multi_node_payload(rng):
    """Two nodes with 8 GPUs each; node names sort differently as strings and as numbers."""
    a, b = gpu_payload(rng, 8), gpu_payload(rng, 8)
    for n in (a, b):
        n["nodes"]["b200-8d"]["temperature_celsius_avg"] = {str(g): rng.uniform(30, 80) for g in range(8)}
    return {"gpus": 16, "total_time": 100,
            "nodes": {"b200-8d": a["nodes"]["b200-8d"], "b200-8b": b["nodes"]["b200-8d"]}}


@unittest.skipUnless(NODE, "node not installed")
class JsJobPageTests(unittest.TestCase):
    def payloads(self):
        rng = random.Random(3)
        out = [gpu_payload(rng, g) for g in (1, 2, 4, 8, 8, 8)] + [multi_node_payload(rng)]
        out += [FIXTURES[n]["payload"] for n in FIXTURES if isinstance(FIXTURES[n]["payload"], dict)]
        return out

    def test_gpu_means_match_job_row(self):
        for p in self.payloads():
            nodes = jw.node_details(p)
            want = jw.derive_metrics(p)
            got = run_js("return core.gpuTable(data).summary;", nodes)
            for key in jw.MEAN_FIELDS:
                if want[key] is None:
                    self.assertIsNone(got[key], key)
                else:
                    assert_close(self, got[key], want[key], key)
            self.assertEqual(got["low_duty"], want["low_duty_gpus"])
            self.assertEqual(got["mem_peak_b"], want["gpu_mem_peak_b"])
            if want["gpu_mem_peak_pct"] is None:
                self.assertIsNone(got["mem_peak_pct"])
            else:
                assert_close(self, got["mem_peak_pct"], want["gpu_mem_peak_pct"], "mem_peak_pct")

    def test_gpu_rows_scale_and_order(self):
        nodes = {"b200-8d": {"cpus": 8, "cpu_eff": 50.0, "mem_peak_b": 1, "mem_total_b": 4, "gpus": {
            "10": {"gpu_utilization": 12.5},
            "2": {"gpu_utilization": 90, "sm_util_percent_avg": 0.4137, "power_usage_milliwatts_avg": 564672.8,
                  "gpu_used_memory": 29640556544, "gpu_total_memory": 192265846784,
                  "temperature_celsius_avg": 49.1, "fp16_util_percent_max": 0, "fp64_util_percent_max": 0.0003,
                  "nvlink_total_rx_per_sec_avg": 2 * 1024 ** 3, "pcie_tx_per_sec_avg": 1024 ** 3}}}}
        rows = run_js("return core.gpuTable(data).gpus;", nodes)
        self.assertEqual([(r["node"], r["minor"]) for r in rows], [("b200-8d", "2"), ("b200-8d", "10")])
        g = rows[0]
        assert_close(self, g["sm"], 41.37)
        assert_close(self, g["power_w"], 564.6728)
        assert_close(self, g["mem_pct"], 29640556544 / 192265846784 * 100)
        self.assertEqual(g["fp16_seen"], False)
        self.assertEqual(g["fp64_seen"], True)
        assert_close(self, g["nvlink_rx_gbs"], 2.0)
        assert_close(self, g["pcie_tx_gbs"], 1.0)
        self.assertIsNone(g["tc"])            # missing stays null, never 0
        self.assertIsNone(rows[1]["sm"])
        self.assertIsNone(rows[1]["mem_pct"])

    def test_node_rows(self):
        nodes = {"b200-8d": {"cpus": 8, "cpu_eff": 37.3, "mem_peak_b": 536080384, "mem_total_b": 17179869184,
                             "gpus": {}},
                 "b200-8b": {"cpus": None, "cpu_eff": None, "mem_peak_b": 5, "mem_total_b": 0, "gpus": {}}}
        rows = run_js("return core.nodeRows(data);", nodes)
        self.assertEqual([r["node"] for r in rows], ["b200-8d", "b200-8b"])
        assert_close(self, rows[0]["mem_pct"], 536080384 / 17179869184 * 100)
        self.assertIsNone(rows[1]["mem_pct"])   # total 0 -> no percentage
        self.assertEqual(rows[0]["gpus"], 0)

    def test_overflow_becomes_null(self):
        nodes = {"n": {"cpus": 1, "cpu_eff": 1.0, "mem_peak_b": 1e308, "mem_total_b": 1e-308, "gpus": {
            "0": {"sm_util_percent_avg": 1e308, "gpu_used_memory": 1e308, "gpu_total_memory": 1e-308,
                  "nvlink_total_rx_per_sec_avg": 1e308, "power_usage_milliwatts_avg": 1e308},
            "1": {"sm_util_percent_avg": 1e308, "power_usage_milliwatts_avg": 1e308}}}}
        # checked inside JS: JSON.stringify(Infinity) is null and would hide the bug
        body = ("const t = core.gpuTable(data), n = core.nodeRows(data);"
                "const vals = [];"
                "for (const g of t.gpus) vals.push(g.sm, g.mem_pct, g.nvlink_rx_gbs, g.power_w);"
                "vals.push(t.summary.sm, t.summary.mem_peak_pct, t.summary.power_w, n[0].mem_pct);"
                "return vals.map(v => v === null ? 'null' : Number.isFinite(v) ? 'finite' : String(v));")
        got = run_js(body, nodes)
        self.assertNotIn("Infinity", got)
        self.assertNotIn("NaN", got)

    def test_malformed_containers(self):
        nodes = {"a": None, "b": {"gpus": "bad"}, "c": {"gpus": {"0": None, "1": {"gpu_utilization": 50}}},
                 "d": {"gpus": ["x"]}}
        got = run_js("const t = core.gpuTable(data); const n = core.nodeRows(data);"
                     "return [t.gpus.map(g => g.node + ':' + g.minor), n.map(r => r.node + ':' + r.gpus)];", nodes)
        self.assertEqual(got[0], ["c:0", "c:1"])
        self.assertEqual(got[1], ["a:0", "b:0", "c:2", "d:0"])

    def test_lifecycle_text(self):
        def r(**kw):
            return row_from(sacct_line(**kw), NOW_S)[0]
        rows = [r(jobid="1", state="PENDING", start=str(NOW_S + 3600), end="Unknown", elapsed="0", nodes="None assigned"),
                r(jobid="2", state="CANCELLED by 1001", start="Unknown", elapsed="0", nodes="None assigned"),
                r(jobid="3", state="RUNNING", end="Unknown"),
                r(jobid="4")]
        got = run_js("return data.map(core.lifecycle);", rows)
        self.assertEqual(got[0], {"start": None, "end": None, "label": "pending"})
        self.assertEqual(got[1], {"start": None, "end": None, "label": "never started"})
        self.assertEqual(got[2]["end"], None)
        self.assertEqual(got[2]["label"], "running")
        self.assertIsNotNone(got[2]["start"])
        self.assertEqual(got[3]["label"], None)
        self.assertIsNotNone(got[3]["end"])


def note_row(**kw):
    """Job row with only the fields jobNotes reads; defaults trigger no note."""
    row = {"summary_gpus": 8, "low_duty_gpus": 0, "coverage": {"gpu_pct": 1.0, "gpu_mem": 1.0},
           "gpu_mem_peak_b": 100 * 1024 ** 3, "gpu_mem_peak_pct": 55.9, "cpu_eff": 40.0, "alloc_cpus": 64}
    row.update(kw)
    return row


@unittest.skipUnless(NODE, "node not installed")
class JsJobNotesTests(unittest.TestCase):
    def notes(self, rows):
        return run_js("return data.map(core.jobNotes);", rows)

    def test_limits_exported(self):
        got = run_js("return core.NOTE_LIMITS;", None)
        self.assertEqual(got, {"low_gpu_pct": 20, "gpu_mem_peak_pct": 25, "cpu_eff": 20})
        self.assertEqual(got["low_gpu_pct"], jw.LOW_DUTY_PCT)

    def test_no_notes_for_healthy_job(self):
        self.assertEqual(self.notes([note_row()]), [[]])

    def test_low_use_gpus(self):
        got = self.notes([note_row(low_duty_gpus=3), note_row(summary_gpus=1, low_duty_gpus=1),
                          note_row(low_duty_gpus=None)])
        self.assertEqual(got[0], ["3 of 8 GPUs averaged under 20 % busy (GPU %)."])
        self.assertEqual(got[1], ["1 of 1 GPU averaged under 20 % busy (GPU %)."])
        self.assertEqual(got[2], [])

    def test_partial_coverage(self):
        got = self.notes([note_row(coverage={"gpu_pct": 0.5, "power_w": 0.75, "sm": 1.0, "tc": None})])
        self.assertEqual(got[0], ["Some GPUs have no value for: GPU %, power."])

    def test_gpu_memory_threshold(self):
        got = self.notes([note_row(gpu_mem_peak_pct=25.0),
                          note_row(gpu_mem_peak_pct=24.9, gpu_mem_peak_b=int(44.8 * 1024 ** 3)),
                          note_row(gpu_mem_peak_pct=0.4, gpu_mem_peak_b=762970112),
                          note_row(gpu_mem_peak_pct=None, gpu_mem_peak_b=None)])
        self.assertEqual(got[0], [])
        self.assertEqual(got[1], ["GPU memory peaked at 44.8 GB, 24.9 % of the card (shown when under 25 %)."])
        self.assertEqual(got[2], ["GPU memory peaked at 0.7 GB, 0.4 % of the card (shown when under 25 %)."])
        self.assertEqual(got[3], [])

    def test_cpu_efficiency_threshold(self):
        got = self.notes([note_row(cpu_eff=20.0), note_row(cpu_eff=6.3125, alloc_cpus=128),
                          note_row(cpu_eff=0.018, alloc_cpus=1), note_row(cpu_eff=None)])
        self.assertEqual(got[0], [])
        self.assertEqual(got[1], ["CPU efficiency 6.3 % over 128 allocated cores (shown when under 20 %)."])
        self.assertEqual(got[2], ["CPU efficiency under 0.1 % over 1 allocated core (shown when under 20 %)."])
        self.assertEqual(got[3], [])

    def test_order_and_fixture_rows(self):
        got = self.notes([note_row(low_duty_gpus=8, coverage={"gpu_pct": 0.5}, gpu_mem_peak_pct=3.0,
                                   gpu_mem_peak_b=5703729152, cpu_eff=6.3, alloc_cpus=128)])[0]
        self.assertEqual([n.split(" ")[0] for n in got], ["8", "Some", "GPU", "CPU"])
        # real fixture rows: the function accepts whatever build_row produces
        rows = [row_from(fixture_line(n), NOW_S)[0] for n in FIXTURES]
        for r, notes in zip(rows, self.notes(rows)):
            self.assertIsInstance(notes, list, r["jobid"])
            for n in notes:
                self.assertNotIn("NaN", n)
                self.assertNotIn("undefined", n)


if __name__ == "__main__":
    unittest.main()

@unittest.skipUnless(NODE, "node not installed")
class JsTimeseriesTests(unittest.TestCase):
    def js(self, expr, data=None):
        return run_js("return " + expr + ";", data)

    def test_steps(self):
        self.assertEqual(self.js("core.TS_STEPS"),
                         [["30", "30 s"], ["60", "1 min"], ["120", "2 min"], ["300", "5 min"], ["auto", "auto"]])

    def test_ticks(self):
        self.assertEqual(self.js("core.tsTicks(100, 4)"), [0, 25, 50, 75, 100])
        self.assertEqual(self.js("core.tsTicks(73.6, 4)"), [0, 20, 40, 60, 80])
        self.assertEqual(self.js("core.tsTicks(1000, 4)"), [0, 250, 500, 750, 1000])
        self.assertEqual(self.js("core.tsTicks(85.9, 4)"), [0, 25, 50, 75, 100])
        self.assertEqual(self.js("core.tsTicks(0, 4)"), [0, 1])

    def test_time_axis(self):
        self.assertEqual(self.js("core.tsTimeAxis(12.2*3600)"), {"unit": "h", "div": 3600, "ticks": [0, 5, 10, 15]})
        self.assertEqual(self.js("core.tsTimeAxis(1800)")["unit"], "min")
        self.assertEqual(self.js("core.tsTimeAxis(1800)")["div"], 60)

    def test_nearest(self):
        pts = [[0, 1], [30, 2], [60, 3]]
        self.assertEqual([self.js(f"core.tsNearest(data, {t})", pts) for t in (-5, 14, 16, 999)], [0, 0, 1, 2])
        self.assertEqual(self.js("core.tsNearest([], 5)"), -1)

    def test_gpu_labels(self):
        one = [{"key": "gpu08/0", "host": "gpu08", "minor": "0"}, {"key": "gpu08/1", "host": "gpu08", "minor": "1"}]
        self.assertEqual(self.js("core.tsGpuLabels(data)", one), {"gpu08/0": "GPU 0", "gpu08/1": "GPU 1"})
        two = one[:1] + [{"key": "gpu07/0", "host": "gpu07", "minor": "0"}]
        self.assertEqual(self.js("core.tsGpuLabels(data)", two), {"gpu08/0": "gpu08/0", "gpu07/0": "gpu07/0"})

    def test_step_text(self):
        t = lambda b: self.js("core.tsStepText(data)", b)  # noqa: E731
        self.assertEqual(t({"step_s": 120, "agg": "max", "coarsened": False}), "2 min steps, peak per window")
        self.assertEqual(t({"step_s": 30, "agg": "avg", "coarsened": False}), "30 s steps (raw samples)")
        self.assertEqual(t({"step_s": 300, "agg": "avg", "coarsened": True, "requested_step": 30}),
                         "5 min steps (30 s would exceed 5000 points), average per window")
        self.assertEqual(t({"step_s": 600, "agg": "avg", "coarsened": False, "requested_step": None}),
                         "10 min steps (auto), average per window")
        self.assertEqual(t({"step_s": 120, "agg": "avg", "coarsened": True, "requested_step": 30, "max_points": 2500}),
                         "2 min steps (30 s would exceed 2500 points), average per window")

    def render(self, body, expr):
        return run_js(STUB_DOM + "self.JobstatsCore = core; require(%s);"
                      "const c = mk('div'); const h = self.JobstatsCharts.render(c, data, core.tsGpuLabels(data.gpus), {});"
                      "const cards = c.children[0].children; %s" % (json.dumps(str(STATIC / "jobstats-charts.js")), expr), body)

    def test_two_hosts_same_minor_look_different(self):
        gpus = [{"key": h + "/0", "host": h, "minor": "0"} for h in ("gpu07", "gpu08")]
        series = {g["key"]: [[0, 10], [60, 20]] for g in gpus}
        body = {"step_s": 60, "agg": "avg", "start": 0, "end": 60, "gpus": gpus,
                "charts": {"duty": {"title": "GPU duty", "unit": "%", "kind": "gpu", "ymax": 100, "allocated": None,
                                    "series": series}}}
        got = self.render(body, "const p = cards[0].children[1].children.find(x => x.attrs.class === 'js-ts-lines').children;"
                                "return {paths: p.map(x => [x.attrs.stroke, x.attrs['stroke-dasharray'] || ''] ), styles: h.styles};")
        (c1, d1), (c2, d2) = got["paths"]
        self.assertNotEqual((c1, d1), (c2, d2))
        self.assertEqual(got["styles"]["gpu08/0"]["dash"], d2)

    def test_gpu_memory_axis_ends_at_card_total(self):
        body = {"step_s": 60, "agg": "avg", "start": 0, "end": 60, "gpus": [{"key": "a/0", "host": "a", "minor": "0"}],
                "charts": {"gpu_mem": {"title": "GPU memory", "unit": "GB", "kind": "gpu", "ymax": 79.6, "allocated": None,
                                       "series": {"a/0": [[0, 41.0], [60, 41.5]]}}}}
        ticks = self.render(body, "const g = cards[0].children[1].children.find(x => x.attrs.class === 'js-ts-gl');"
                                  "return g.children.filter(x => x.tag === 'text' && x.attrs['text-anchor'] === 'end').map(x => x.textContent);")
        self.assertEqual(ticks[-1], "79.6")

    def test_chart_order_matches_server(self):
        import jobstats_prom
        self.assertEqual(self.js("core.TS_ORDER"), [c["name"] for c in jobstats_prom.CHARTS])

    def test_new_scripts_parse(self):
        for name in ("jobstats-charts.js", "jobstats.js", "jobstats-core.js", "jobstats-scatter.js"):
            proc = subprocess.run([NODE, "--check", str(STATIC / name)], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, name + ": " + proc.stderr)

    def test_page_loads_charts_script_with_new_version(self):
        html = (STATIC / "jobstats.html").read_text()
        self.assertIn('src="jobstats-charts.js?v=m10-ui"', html)
        self.assertNotIn("m4-3-user", html)
        self.assertLess(html.index("jobstats-core.js"), html.index("jobstats-charts.js"))
        self.assertLess(html.index("jobstats-charts.js"), html.index('src="jobstats.js'))



def sc_row(jobid, **kw):
    """Synthetic Explorer row with the fields the scatter helpers read."""
    r = {"jobid": jobid, "name": "train", "array_job": None, "not_started": False, "alloc_gpus": 1,
         "end": 1793003700, "summary_state": "ok", "gpu_pct": 50.0, "sm": 30.0, "gpu_hours": 1.0,
         "low_duty_gpus": 0, "coverage": {"gpu_pct": 1.0, "sm": 1.0}, "summary_gpus": 1}
    r.update(kw)
    return r


@unittest.skipUnless(NODE, "node not installed")
class JsScatterTests(unittest.TestCase):
    def test_split_reasons_and_order(self):
        rows = [
            sc_row("ns", not_started=True, alloc_gpus=0, end=None, summary_state="missing", gpu_hours=0),
            sc_row("cpu", alloc_gpus=0, end=None, summary_state="missing", gpu_hours=0),
            sc_row("run", end=None, summary_state="missing", gpu_hours=4.0),
            sc_row("p1", gpu_hours=2.0),
            sc_row("nosum", summary_state="short", gpu_hours=0.5),
            sc_row("nosm", sm=None, gpu_hours=3.0),
            sc_row("p2", gpu_hours=6.0),
        ]
        out = run_js("return core.scatterSplit(data);", rows)
        ex = out["excluded"]
        self.assertEqual(ex["not_started"]["jobs"], 1)
        self.assertEqual(ex["cpu_only"]["jobs"], 1)
        self.assertEqual(ex["running"], {"jobs": 1, "gpu_hours": 4.0})
        self.assertEqual(ex["no_summary"], {"jobs": 1, "gpu_hours": 0.5})
        self.assertEqual(ex["no_value"], {"jobs": 1, "gpu_hours": 3.0})
        self.assertEqual([r["jobid"] for r in out["points"]], ["p1", "p2"])
        self.assertEqual(out["plotted"], {"jobs": 2, "gpu_hours": 8.0})
        self.assertEqual(out["total_gpu_hours"], 15.5)

    def test_split_missing_gpu_pct_is_no_value(self):
        out = run_js("return core.scatterSplit(data);", [sc_row("a", gpu_pct=None)])
        self.assertEqual(out["excluded"]["no_value"]["jobs"], 1)
        self.assertEqual(out["points"], [])

    def test_scatter_empty(self):
        out = run_js("return core.scatterSplit([]);", None)
        self.assertEqual(out["plotted"], {"jobs": 0, "gpu_hours": 0})
        self.assertEqual(out["points"], [])
        self.assertEqual(out["total_gpu_hours"], 0)

    def colors(self, rows, mode="name"):
        body = ("const c = core.scatterColors(data, %s);"
                "return {legend: c.legend, other: c.other_groups, of: data.map(c.colorOf),"
                " palette: core.SCATTER_COLORS, gray: core.SCATTER_OTHER};") % json.dumps(mode)
        return run_js(body, rows)

    def test_colors_top8_and_ties(self):
        # groups g0..g9 with gpu_hours 10..1, except g6 and g7 both 3 -> key order decides
        hours = [10, 9, 8, 7, 6, 5, 3, 3, 2, 1]
        rows = [sc_row(str(i), name="g%d" % i, gpu_hours=h) for i, h in enumerate(hours)]
        rows[7]["name"] = "a-tie"      # "a-tie" < "g6": comes first among the tied pair
        out = self.colors(rows)
        self.assertEqual([e["key"] for e in out["legend"]], ["g0", "g1", "g2", "g3", "g4", "g5", "a-tie", "g6"])
        self.assertEqual([e["color"] for e in out["legend"]], out["palette"])
        self.assertEqual(out["other"], 2)
        self.assertEqual(out["of"][8], out["gray"])
        self.assertEqual(out["of"][9], out["gray"])
        self.assertEqual(out["of"][0], out["palette"][0])
        self.assertEqual(out["legend"][0]["gpu_hours"], 10)

    def test_palette_values(self):
        out = self.colors([])
        self.assertEqual(out["palette"], ["#60a5fa", "#f59e0b", "#34d399", "#f87171",
                                          "#a78bfa", "#22d3ee", "#d4a373", "#94a3b8"])
        self.assertEqual(out["gray"], "#6b7280")
        self.assertEqual(out["legend"], [])
        self.assertEqual(out["other"], 0)

    def test_colors_follow_mode(self):
        rows = [sc_row("1", name="run-1"), sc_row("2", name="run-2")]
        self.assertEqual(len(self.colors(rows, "name")["legend"]), 2)
        fam = self.colors(rows, "family")["legend"]
        self.assertEqual([e["key"] for e in fam], ["run"])
        self.assertEqual(fam[0]["gpu_hours"], 2)

    def test_colors_per_user(self):
        rows = [sc_row("1", name="run-1", user="alice", gpu_hours=1), sc_row("2", name="run-2", user="bob", gpu_hours=3)]
        body = ("const c = core.scatterColors(data, 'family', %s);"
                "return [c.legend.map(e => [e.key, e.label, e.user, e.gpu_hours]), data.map(c.colorOf)];")
        blue, amber = run_js("return core.SCATTER_COLORS.slice(0, 2);", None)
        self.assertEqual(run_js(body % "true", rows), [[["bob\x1frun", "run-2", "bob", 3],
                                                        ["alice\x1frun", "run-1", "alice", 1]], [amber, blue]])
        self.assertEqual(run_js(body % "false", rows), [[["run", "run", None, 4]], [blue, blue]])

    def test_colors_empty_and_markup_names(self):
        out = self.colors([sc_row("1", name=""), sc_row("2", name="<b>&x", gpu_hours=2)])
        self.assertEqual([e["key"] for e in out["legend"]], ["<b>&x", ""])
        self.assertEqual(out["of"], [out["palette"][1], out["palette"][0]])

    def test_radius(self):
        out = run_js("const r = core.scatterRadius;"
                     "return [r(100, 100, 'gpuh'), r(25, 100, 'gpuh'), r(0.0001, 100, 'gpuh'),"
                     " r(5, 0, 'gpuh'), r(5, 5, 'equal'), r(0, 0, 'gpuh'), r(7, 7, 'gpuh')];", None)
        self.assertEqual(out[0], 18)
        self.assertAlmostEqual(out[1], 9)
        self.assertEqual(out[2:], [2, 2, 3, 2, 18])

    def test_bucket(self):
        out = run_js("return [1, 2, 7, 8, 16].map(core.scatterBucket);", None)
        self.assertEqual(out, ["1", "2-7", "2-7", "8+", "8+"])

    def test_marks(self):
        rows = [
            sc_row("ring", low_duty_gpus=1, alloc_gpus=8, summary_gpus=8),
            sc_row("cov", coverage={"gpu_pct": 1, "sm": 0.5}),
            sc_row("cov2", coverage={"gpu_pct": 0.75, "sm": 1}),
            sc_row("fewer", alloc_gpus=8, summary_gpus=6),
            sc_row("ok"),
            sc_row("nullcov", coverage=None),
            sc_row("nullcov_fewer", coverage=None, alloc_gpus=4, summary_gpus=2),
        ]
        out = run_js("return data.map(core.scatterMarks);", rows)
        self.assertEqual(out, [
            {"ring": True, "hollow": False}, {"ring": False, "hollow": True}, {"ring": False, "hollow": True},
            {"ring": False, "hollow": True}, {"ring": False, "hollow": False}, {"ring": False, "hollow": False},
            {"ring": False, "hollow": True},
        ])

    def hit(self, dots, points):
        body = ("const idx = core.scatterIndex(data.dots);"
                "return data.points.map(([x, y]) => { const d = core.scatterHit(idx, x, y);"
                " return d ? d.row.jobid : null; });")
        return run_js(body, {"dots": dots, "points": points})

    def test_hit(self):
        dots = [{"x": 100, "y": 100, "r": 18, "row": {"jobid": "big"}},
                {"x": 130, "y": 100, "r": 2, "row": {"jobid": "small"}}]
        self.assertEqual(self.hit(dots, [[115, 100], [124, 100], [100, 140]]), ["big", "small", None])
        # both hit at (113, 100): big 13 <= 18, mid 7 <= 10 -> nearest centre wins
        mid = [dots[0], {"x": 120, "y": 100, "r": 10, "row": {"jobid": "mid"}}]
        self.assertEqual(self.hit(mid, [[113, 100], [109, 100]]), ["mid", "big"])
        twin = dots + [{"x": 100, "y": 100, "r": 5, "row": {"jobid": "twin"}}]
        self.assertEqual(self.hit(twin, [[100, 100]]), ["big"])

    def test_hit_across_cells_and_empty(self):
        # a dot of radius 40 is hittable 39 px away, past the 24 px grid cell
        dots = [{"x": 10, "y": 10, "r": 40, "row": {"jobid": "huge"}}]
        self.assertEqual(self.hit(dots, [[49, 10], [10, 51]]), ["huge", None])
        self.assertEqual(self.hit([], [[0, 0]]), [None])


@unittest.skipUnless(NODE, "node not installed")
class JsScatterAxesTests(unittest.TestCase):
    """X and Y axis pickers (spec 2026-11-26-explorer-scatter-axes-design.md): core helpers."""

    def test_axes_table(self):
        out = run_js("return {axes: core.SCATTER_AXES, mean: core.MEAN_KEYS, min: core.SCATTER_OCC_SM_MIN_SM};", None)
        axes = out["axes"]
        self.assertEqual([a["key"] for a in axes], ["gpu_pct", "sm", "occ", "occ_sm", "tc", "dram", "fp32"])
        for a in axes:
            if a["field"] is not None:
                self.assertIn(a["field"], out["mean"])
                self.assertEqual(a["needs"], [a["field"]])
        occ_sm = next(a for a in axes if a["key"] == "occ_sm")
        self.assertIsNone(occ_sm["field"])
        self.assertEqual(occ_sm["needs"], ["occ", "sm"])
        self.assertEqual([a["label"] for a in axes],
                         ["GPU duty % (NVML)", "SM activity %", "Occupancy %", "Occupancy / SM %",
                          "Tensor pipe %", "DRAM bandwidth %", "FP32 pipe %"])
        self.assertEqual([a["axis"] for a in axes],
                         ["GPU duty %", "SM %", "OCC %", "OCC/SM %", "TC %", "DRAM %", "FP32 %"])
        self.assertEqual(out["min"], 5)

    def test_scatter_value(self):
        cases = [
            ({"tc": 12.5}, "tc"), ({"tc": None}, "tc"), ({"dram": 40}, "dram"), ({"gpu_pct": 0}, "gpu_pct"),
            ({"occ": 15, "sm": 48}, "occ_sm"), ({"occ": 60, "sm": 50}, "occ_sm"), ({"occ": 1, "sm": 4.9}, "occ_sm"),
            ({"occ": 1, "sm": None}, "occ_sm"), ({"occ": None, "sm": 50}, "occ_sm"), ({"occ": 0, "sm": 50}, "occ_sm"),
            ({"tc": 5}, "bogus"),
        ]
        out = run_js("return data.map(([r, k]) => core.scatterValue(r, k));", cases)
        self.assertEqual(out, [12.5, None, 40, 0, 31.25, 100, None, None, None, 0, None])
        # NaN / Infinity cannot travel through JSON; check them inside Node
        nf = run_js("return [core.scatterValue({sm: NaN}, 'sm'), core.scatterValue({sm: Infinity}, 'sm'),"
                    " core.scatterValue({occ: NaN, sm: 50}, 'occ_sm')];", None)
        self.assertEqual(nf, [None, None, None])

    def split_rows(self):
        return [
            sc_row("ns", not_started=True, alloc_gpus=0, end=None, summary_state="missing", gpu_hours=0),
            sc_row("cpu", alloc_gpus=0, end=None, summary_state="missing", gpu_hours=0),
            sc_row("run", end=None, summary_state="missing", gpu_hours=4.0),
            sc_row("p1", gpu_hours=2.0),
            sc_row("nosum", summary_state="short", gpu_hours=0.5),
            sc_row("nosm", sm=None, gpu_hours=3.0),
            sc_row("p2", gpu_hours=6.0),
        ]

    def test_split_default_axes_unchanged(self):
        out = run_js("return [core.scatterSplit(data), core.scatterSplit(data, 'gpu_pct', 'sm')];", self.split_rows())
        for sp in out:
            ex = sp["excluded"]
            self.assertEqual(set(ex), {"not_started", "cpu_only", "running", "no_summary", "low_sm", "no_value"})
            self.assertEqual(ex["not_started"]["jobs"], 1)
            self.assertEqual(ex["cpu_only"]["jobs"], 1)
            self.assertEqual(ex["running"], {"jobs": 1, "gpu_hours": 4.0})
            self.assertEqual(ex["no_summary"], {"jobs": 1, "gpu_hours": 0.5})
            self.assertEqual(ex["no_value"], {"jobs": 1, "gpu_hours": 3.0})
            self.assertEqual(ex["low_sm"], {"jobs": 0, "gpu_hours": 0})
            self.assertEqual([r["jobid"] for r in sp["points"]], ["p1", "p2"])
            self.assertEqual(sp["plotted"], {"jobs": 2, "gpu_hours": 8.0})
            self.assertEqual(sp["total_gpu_hours"], 15.5)

    def test_split_follows_axes(self):
        rows = [sc_row("a", sm=None, tc=20, dram=30), sc_row("b", sm=40, tc=None, dram=30)]
        out = run_js("return [core.scatterSplit(data, 'sm', 'tc'), core.scatterSplit(data, 'gpu_pct', 'dram')];", rows)
        self.assertEqual(out[0]["excluded"]["no_value"]["jobs"], 2)
        self.assertEqual(out[0]["points"], [])
        self.assertEqual(out[1]["excluded"]["no_value"]["jobs"], 0)
        self.assertEqual([r["jobid"] for r in out[1]["points"]], ["a", "b"])

    def test_split_low_sm_before_no_value(self):
        rows = [sc_row("a", sm=2, occ=None, gpu_hours=1.5), sc_row("b", sm=2, occ=1, gpu_hours=2.5),
                sc_row("c", sm=5, occ=None), sc_row("d", sm=5, occ=2)]
        body = ("const a = core.scatterSplit(data, 'sm', 'occ_sm'), b = core.scatterSplit(data, 'sm', 'occ');"
                "return [a, b, a.points.map(r => core.scatterValue(r, 'occ_sm'))];")
        a, b, vals = run_js(body, rows)
        self.assertEqual(a["excluded"]["low_sm"], {"jobs": 2, "gpu_hours": 4.0})
        self.assertEqual(a["excluded"]["no_value"], {"jobs": 1, "gpu_hours": 1.0})
        self.assertEqual([r["jobid"] for r in a["points"]], ["d"])
        self.assertEqual(vals, [40])
        self.assertEqual(b["excluded"]["low_sm"], {"jobs": 0, "gpu_hours": 0})
        self.assertEqual([r["jobid"] for r in b["points"]], ["b", "d"])
        self.assertEqual(b["excluded"]["no_value"]["jobs"], 2)

    def test_marks_follow_axes(self):
        rows = [sc_row("tc", tc=10, coverage={"gpu_pct": 1, "sm": 1, "tc": 0.5}),
                sc_row("occ", occ=10, coverage={"gpu_pct": 1, "sm": 1, "occ": 0.5}),
                sc_row("fewer", tc=10, occ=10, alloc_gpus=8, summary_gpus=6)]
        body = ("const pairs = [['sm', 'tc'], ['gpu_pct', 'sm'], ['sm', 'occ_sm'], ['dram', 'fp32']];"
                "return data.map(r => pairs.map(([x, y]) => core.scatterMarks(r, x, y).hollow));")
        out = run_js(body, rows)
        self.assertEqual(out[0], [True, False, False, False])
        self.assertEqual(out[1], [False, False, True, False])
        self.assertEqual(out[2], [True, True, True, True])


# STUB_DOM plus a canvas whose 2D context records every method call, and an innerHTML trap.
SC_STUB = STUB_DOM + (
    "global.__calls=[];global.__inner=[];"
    "const mk0=document.createElement;"
    "document.createElement=function(tag){const e=mk0(tag);"
    "Object.defineProperty(e,'innerHTML',{set(v){__inner.push(v)},get(){return ''}});"
    "e.getBoundingClientRect=()=>({left:0,top:0,width:600,height:400});"
    "if(tag==='canvas'){e.__id=Math.random();const rec={getImageData:()=>({image:true})};"
    "e.getContext=()=>new Proxy(rec,{get(t,p){if(p in t)return t[p];"
    "return (...a)=>{__calls.push({c:e.__id,m:String(p),a})}},set(t,p,v){t[p]=v;return true}});}"
    "return e};"
    "function walk(e,f){f(e);(e.children||[]).forEach(c=>{if(c&&typeof c==='object')walk(c,f)})}"
    "function texts(e){const t=[];walk(e,x=>{if(x.textContent)t.push(x.textContent)});return t}"
    "function byTag(e,tag){const t=[];walk(e,x=>{if(x.tag===tag)t.push(x)});return t}"
)


@unittest.skipUnless(NODE, "node not installed")
class JsScatterRenderTests(unittest.TestCase):
    def render(self, rows, expr, opts=None):
        o = {"mode": "name", "size": "gpuh", "split": False}
        o.update(opts or {})
        return run_js(SC_STUB + "self.JobstatsCore = core; require(%s);"
                      "const o = %s; o.onOpen = (r, n) => (self.__open || (() => {}))(r, n);"
                      "const c = mk('div'); const h = self.JobstatsScatter.render(c, data, o);"
                      "const arcs = __calls.filter(x => x.m === 'arc'); %s"
                      % (json.dumps(str(STATIC / "jobstats-scatter.js")), json.dumps(o), expr), rows)

    def test_render_counts_and_panels(self):
        rows = [sc_row("1"), sc_row("2", gpu_hours=4), sc_row("3", alloc_gpus=8, summary_gpus=8),
                sc_row("4", end=None, summary_state="missing", gpu_hours=2)]
        out = self.render(rows, "return {t: texts(c), canv: byTag(c, 'canvas').length, arcs: arcs.length,"
                                " reasons: byTag(c, 'details').map(texts), fn: typeof h.redraw};")
        count = [t for t in out["t"] if t.startswith("Plotted")]
        self.assertEqual(len(count), 1)
        self.assertIn("Plotted 3 jobs", count[0])
        self.assertNotIn("running 1", count[0])
        self.assertIn("running 1 (2.00 GPU-h)", " ".join(out["reasons"][0]))
        self.assertIn("25.0 %", count[0])
        self.assertIn("% of the selection's GPU-hours is not on the plot", count[0])
        self.assertEqual(out["canv"], 1)
        self.assertEqual(out["arcs"], 3)
        self.assertEqual(out["fn"], "function")

    def test_scatter_per_user_legend_shows_labels(self):
        rows = [sc_row(str(i), user=u, name="demo-train_7") for i, u in enumerate(["alice", "bob"])]
        labels = self.render(rows, "return texts(c);", {"mode": "family", "perUser": True})
        self.assertNotIn("\x1f", "".join(labels))
        self.assertEqual("".join(labels).count("demo-train_7"), 2)
        for user in ("alice", "bob"):
            self.assertIn(user, "".join(labels))

    def test_render_split_three_panels(self):
        rows = [sc_row("1"), sc_row("2", alloc_gpus=4, summary_gpus=4), sc_row("3", alloc_gpus=8, summary_gpus=8)]
        out = self.render(rows, "return {t: texts(c), canv: byTag(c, 'canvas').length};", {"split": True})
        self.assertEqual(out["canv"], 3)
        for label in ("1 GPU", "2–7 GPUs", "8+ GPUs"):
            self.assertIn(label, out["t"])

    def test_render_empty(self):
        out = self.render([], "return {t: texts(c), arcs: arcs.length, canv: byTag(c, 'canvas').length};")
        self.assertIn("No jobs to plot", out["t"])
        self.assertEqual(out["arcs"], 0)
        self.assertEqual(out["canv"], 0)
        out = self.render([sc_row("r", end=None, summary_state="missing")], "return texts(c);")
        self.assertIn("No jobs to plot", out)

    def test_render_redraw_after_empty(self):
        out = self.render([], "h.redraw(); return arcs.length;")
        self.assertEqual(out, 0)

    def test_render_clamps_values(self):
        rows = [sc_row("a", gpu_pct=-3, sm=104), sc_row("b", gpu_pct=0, sm=100)]
        out = self.render(rows, "return arcs.map(x => [x.a[0], x.a[1]]);", {"size": "equal"})
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], out[1])
        for x, y in out:
            self.assertTrue(0 < x < 600 and 0 < y < 600, (x, y))

    def test_render_uses_text_nodes(self):
        rows = [sc_row("1", name="<b>&x"), sc_row("2", name="")]
        out = self.render(rows, "return {t: texts(c), inner: __inner};")
        self.assertIn("<b>&x", out["t"])
        self.assertEqual(out["inner"], [])
        src = (STATIC / "jobstats-scatter.js").read_text()
        self.assertNotIn("innerHTML =", src)

    def test_draw_order_largest_first(self):
        rows = [sc_row(str(i), gpu_hours=h) for i, h in enumerate([1, 9, 4, 16, 0.5])]
        out = self.render(rows, "return arcs.map(x => x.a[2]);")
        self.assertEqual(len(out), 5)
        self.assertEqual(out, sorted(out, reverse=True))
        self.assertEqual(out[0], 18)

    def test_aria_label(self):
        out = self.render([sc_row("1"), sc_row("2")], "return byTag(c, 'canvas')[0].attrs['aria-label'];")
        self.assertEqual(out, "Scatter of 2 jobs: GPU duty % against SM %")

    def test_click_opens_job(self):
        rows = [sc_row("only", gpu_pct=50, sm=50)]
        body = ("const cv = byTag(c, 'canvas')[0]; const a = arcs[0].a; const got = [];"
                "self.__open = (r, n) => got.push([r.jobid, n]);"
                "cv.listeners.click.forEach(f => f({clientX: a[0], clientY: a[1], ctrlKey: true, metaKey: false}));"
                "cv.listeners.click.forEach(f => f({clientX: 1, clientY: 1, ctrlKey: false, metaKey: false}));"
                "return got;")
        out = self.render(rows, body)
        self.assertEqual(out, [["only", True]])


@unittest.skipUnless(NODE, "node not installed")
class JsScatterAxesRenderTests(unittest.TestCase):
    """X and Y axis pickers: the renderer follows opts.x / opts.y."""
    render = JsScatterRenderTests.render
    STANDING = ["Duty and SM are measured separately", "GPU-h counts the whole job"]

    def test_render_axis_labels_and_diagonal(self):
        body = ("return {t: __calls.filter(x => x.m === 'fillText').map(x => x.a[0]),"
                " dash: __calls.filter(x => x.m === 'setLineDash' && x.a[0].length > 0).length};")
        rows = [sc_row("1", tc=10, occ=10)]
        out = self.render(rows, body, {"x": "sm", "y": "tc"})
        self.assertIn("SM %", out["t"])
        self.assertIn("TC %", out["t"])
        self.assertNotIn("GPU duty %", out["t"])
        self.assertEqual(out["dash"], 0)
        self.assertFalse([t for t in out["t"] if "(reference)" in t or "(ceiling)" in t], out["t"])
        out = self.render(rows, body, {"x": "sm", "y": "occ"})
        self.assertIn("OCC = SM (ceiling)", out["t"])
        self.assertEqual(out["dash"], 1)
        out = self.render(rows, body, {"x": "occ", "y": "sm"})
        self.assertIn("SM = OCC (floor)", out["t"])
        self.assertNotIn("OCC = SM (ceiling)", out["t"])
        self.assertEqual(out["dash"], 1)
        out = self.render(rows, body)
        self.assertIn("SM = duty (reference)", out["t"])
        self.assertIn("GPU duty %", out["t"])
        self.assertEqual(out["dash"], 1)
        out = self.render(rows, body, {"x": "sm", "y": "gpu_pct"})
        self.assertIn("SM = duty (reference)", out["t"])

    def test_render_dots_use_axis_values(self):
        rows = [sc_row("1", gpu_pct=80, sm=50, tc=10)]
        # stub canvas: 600 px wide, so h = 432; frame ML 40, MR 12, MT 10, MB 34
        sx = lambda v: 40 + v / 100 * (600 - 40 - 12)
        sy = lambda v: 10 + (1 - v / 100) * (432 - 10 - 34)
        out = self.render(rows, "return [arcs[0].a[0], arcs[0].a[1]];", {"x": "sm", "y": "tc"})
        self.assertAlmostEqual(out[0], sx(50))
        self.assertAlmostEqual(out[1], sy(10))
        out = self.render(rows, "return [arcs[0].a[0], arcs[0].a[1]];")
        self.assertAlmostEqual(out[0], sx(80))
        self.assertAlmostEqual(out[1], sy(50))

    def count(self, rows, opts):
        out = self.render(rows, "return byTag(c, 'details').map(d => texts(d).join(' '));", opts)
        self.assertEqual(len(out), 1)
        return out[0]

    def test_render_count_line_wording(self):
        rows = [sc_row("1", tc=10), sc_row("2", tc=None, gpu_hours=2)]
        self.assertIn("no SM or TC value 1 (2.00 GPU-h)", self.count(rows, {"x": "sm", "y": "tc"}))
        self.assertIn("no SM value 1 (2.00 GPU-h)", self.count([sc_row("1"), sc_row("2", sm=None, gpu_hours=2)],
                                                               {"x": "sm", "y": "sm"}))
        line = self.count([sc_row("1", gpu_pct=None, gpu_hours=2), sc_row("2")], {})
        self.assertIn("no GPU duty or SM value 1 (2.00 GPU-h)", line)
        rows = [sc_row("1", sm=50, occ=10), sc_row("2", sm=2, occ=1, gpu_hours=3)]
        line = self.count(rows, {"x": "sm", "y": "occ_sm"})
        self.assertIn("SM under 5 % (occ/SM undefined) 1 (3.00 GPU-h)", line)
        self.assertNotIn("no SM", line)

    def tip(self, rows, opts):
        body = ("global.requestAnimationFrame = (f) => f();"
                "const cv = byTag(c, 'canvas')[0]; const a = arcs[0].a;"
                "const hh = Number(cv.style.height.replace('px', ''));"
                "cv.getBoundingClientRect = () => ({left: 0, top: 0, width: 600, height: hh});"
                "cv.listeners.pointermove.forEach(f => f({clientX: a[0], clientY: a[1]}));"
                "const tip = c.children[c.children.length - 1];"
                "return {hidden: tip.hidden, lines: tip.children.map(l => l.children.map(x => x.textContent))};")
        out = self.render(rows, body, opts)
        self.assertFalse(out["hidden"])
        return [(k.strip(), v) for k, v in out["lines"]]

    def test_render_tooltip_lines(self):
        rows = [sc_row("1", sm=48, occ=15)]
        lines = self.tip(rows, {"x": "sm", "y": "occ_sm"})
        keys = [k for k, _ in lines]
        self.assertEqual(keys[:8], ["Job", "Name", "User", "GPUs", "GPU-h", "Duty", "SM", "OCC/SM"])
        self.assertEqual(lines[7][1], "31.3% (OCC 15.0% of SM 48.0%)")
        self.assertEqual(keys.count("SM"), 1)
        keys = [k for k, _ in self.tip(rows, {})]
        self.assertEqual(keys, ["Job", "Name", "User", "GPUs", "GPU-h", "Duty", "SM", "Low-duty GPUs"])
        # a non-duty, non-SM pair gets one line per axis, labelled by the axis text without "%"
        rows = [sc_row("1", tc=12, dram=40, coverage={"gpu_pct": 1, "sm": 1, "tc": 0.5, "dram": 1})]
        lines = dict(self.tip(rows, {"x": "tc", "y": "dram"}))
        self.assertEqual(lines["TC"], "12.0%")
        self.assertEqual(lines["DRAM"], "40.0%")
        self.assertEqual(lines["Coverage"], "duty 100%, SM 100%, TC 50%")

    def notes(self, opts):
        return self.render([sc_row("1", tc=10, dram=20, occ=10)],
                           "return byTag(c, 'p').map(p => p.textContent);", opts)

    def test_render_pair_note(self):
        presets = {
            ("gpu_pct", "sm"): "The gap between duty and SM is time when a kernel ran but most SMs sat empty.",
            ("sm", "tc"): "Busy SMs with little tensor-core use. Expected for some codes, a lead for others.",
            ("sm", "dram"): "Separates memory-bandwidth-heavy work from the rest of the low-tensor group.",
            ("sm", "occ_sm"): "How full the SMs were while active. Low is normal for large matmul kernels, so read "
                              "it only for a job that already looks slow.",
        }
        for (x, y), text in presets.items():
            out = self.notes({"x": x, "y": y})
            self.assertEqual(out[0], text)
            # The duty/SM note talks about "the line", so it shows only where that line is drawn.
            standing = self.STANDING if (x, y) == ("gpu_pct", "sm") else self.STANDING[1:]
            self.assertEqual(len(out), 1 + len(standing), out)
            for i, s in enumerate(standing):
                self.assertTrue(out[i + 1].startswith(s), out)
        out = self.notes({"x": "tc", "y": "dram"})
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith(self.STANDING[1]), out)
        self.assertEqual(self.notes({})[0], presets[("gpu_pct", "sm")])
        self.assertTrue(self.notes({"x": "sm", "y": "gpu_pct"})[0].startswith(self.STANDING[0]))
        occ = self.notes({"x": "sm", "y": "occ"})
        self.assertEqual(occ[0], "Occupancy counts idle SM-cycles as zero, so it cannot exceed SM activity. "
                                 "The distance below the line is how empty the SMs were while active.")
        self.assertEqual(len(occ), 2, occ)
        flip = self.notes({"x": "occ", "y": "sm"})
        self.assertEqual(flip[0], "Occupancy counts idle SM-cycles as zero, so it cannot exceed SM activity. "
                                  "The distance above the line is how empty the SMs were while active.")
        self.assertEqual(len(flip), 2, flip)

    def test_aria_label_follows_axes(self):
        out = self.render([sc_row("1", tc=10)], "return byTag(c, 'canvas')[0].attrs['aria-label'];",
                          {"x": "sm", "y": "tc"})
        self.assertIn("SM % against TC %", out)
        self.assertEqual(out, "Scatter of 1 jobs: SM % against TC %")

    def test_render_bogus_axis_falls_back(self):
        out = self.render([sc_row("1")], "return byTag(c, 'canvas')[0].attrs['aria-label'];",
                          {"x": "bogus", "y": None})
        self.assertEqual(out, "Scatter of 1 jobs: GPU duty % against SM %")


class JsPageWiringTests(unittest.TestCase):
    html = (STATIC / "jobstats.html").read_text()
    js = (STATIC / "jobstats.js").read_text()

    def test_scatter_view_button(self):
        bar = self.html[self.html.index('id="js-view"'):]
        bar = bar[:bar.index("</div>")]
        self.assertIn('<button type="button" data-v="scatter">Scatter</button>', bar)

    def test_scatter_controls(self):
        for frag in ('id="js-sc-bar"', 'id="js-size"', 'data-v="gpuh"', 'data-v="equal"', 'id="js-split"',
                     'id="js-scatter-wrap"'):
            self.assertIn(frag, self.html)

    def test_scatter_script_order(self):
        h = self.html
        self.assertLess(h.index('src="jobstats-core.js'), h.index('src="jobstats-scatter.js'))
        self.assertLess(h.index('src="jobstats-scatter.js'), h.index('src="jobstats.js'))

    def test_scatter_notes(self):
        note = self.html[self.html.index("How the numbers are computed"):]
        self.assertIn("one dot per job with a summary", note)
        self.assertIn("even the part outside it", note)

    def test_jobs_fetch_uses_query_helper(self):
        self.assertIn("fetch(C.jobsQuery(", self.js)
        self.assertNotIn('"api/jobstats/jobs?from="', self.js)

    def test_asset_versions_bumped(self):
        import re
        refs = re.findall(r'(?:src|href)="(jobstats[\w-]*\.(?:js|css)[^"]*)"', self.html)
        self.assertEqual(len(refs), 7, refs)
        self.assertIn("jobstats-ui.js?v=m10-ui", refs)
        self.assertLess(self.html.index("jobstats-ui.js"), self.html.index('src="jobstats.js'))
        for ref in refs:
            self.assertTrue(ref.endswith("?v=m10-ui"), ref)

    def test_url_keys(self):
        self.assertIn('["jobs", "groups", "scatter"]', self.js)
        self.assertIn('size: "gpuh"', self.js)
        self.assertIn('split: "0"', self.js)
        self.assertIn("JobstatsScatter.render(", self.js)

    def test_axis_controls(self):
        for frag in ('id="js-x"', 'id="js-y"', 'id="js-preset"'):
            self.assertIn(frag, self.html)
        bar = self.html[self.html.index('id="js-sc-bar"'):]
        self.assertLess(bar.index('id="js-preset"'), bar.index('id="js-x"'))
        self.assertLess(bar.index('id="js-y"'), bar.index('id="js-size"'))
        group = self.html[self.html.index('id="js-preset"'):]
        group = group[:group.index("</div>")]
        for x, y, label in (("gpu_pct", "sm", "Duty vs SM"), ("sm", "tc", "SM vs tensor"),
                            ("sm", "dram", "SM vs DRAM"), ("sm", "occ_sm", "SM vs occ/SM")):
            self.assertIn('<button type="button" data-x="%s" data-y="%s">%s</button>' % (x, y, label), group)
        self.assertEqual(group.count("<button"), 4)

    def test_axis_url_state(self):
        self.assertIn('x: "gpu_pct"', self.js)
        self.assertIn('y: "sm"', self.js)
        self.assertIn('st.x = pick(p.get("x"), AXIS_KEYS, DEF.x)', self.js)
        self.assertIn('st.y = pick(p.get("y"), AXIS_KEYS, DEF.y)', self.js)
        self.assertIn('"size", "split", "x", "y"]', self.js)
        self.assertIn("x: st.x, y: st.y", self.js)
        self.assertIn("C.SCATTER_AXES.map(", self.js)

    def test_axis_scatter_note(self):
        note = self.html[self.html.index("How the numbers are computed"):]
        self.assertIn("Scatter: one dot per job with a summary; position is the job's mean of the two chosen metrics "
                      "over its GPUs. OCC/SM is occupancy divided by SM activity and is left out when SM is under 5 %. "
                      "Ring and hollow mark uneven or incomplete GPUs.", " ".join(note.split()))


# Enough DOM, fetch, location and history to run jobstats.js under Node. Two focus targets are rebuilt
# on redraw. Other selectors get stable elements. Fetch calls wait in `fetches` until respond().
PAGE_STUB = r"""
class Node {}
function mk(tag) {
  const e = Object.create(Node.prototype);
  Object.assign(e, { tag, attrs: {}, children: [], style: { setProperty() {} }, listeners: {}, dataset: {},
    textContent: '', value: '', hidden: false, className: '',
    classList: { add() {}, remove() {}, toggle() {} },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k]; },
    removeAttribute(k) { delete this.attrs[k]; },
    append(...k) { this.children.push(...k); }, replaceChildren(...k) { this.children = k; },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    getBoundingClientRect() { return { width: 600, height: 20 }; },
    contains(x) { return x === this || this.children.some(c => c instanceof Node && c.contains(x)); },
    focus() { document.activeElement = this; }, select() {} });
  Object.defineProperty(e, 'rows', { get() { return this.children; } });
  let head = null, bodies = null;
  Object.defineProperty(e, 'tHead', { get() { return head || (head = mk('thead')); } });
  Object.defineProperty(e, 'tBodies', { get() { return bodies || (bodies = [mk('tbody')]); } });
  return e;
}
const els = {};
const docListeners = {};
global.Node = Node;
global.document = {
  querySelector: (s) => s === '#js-stats button' ? els['#js-stats'].children.find(c => c.tag === 'button')
    : s === '#js-groups .js-fold' ? els['#js-groups'].tBodies[0].children[0]?.children
        .map(tr => tr.children[0].children[0]).find(b => b.className === 'js-fold')
    : els[s] || (els[s] = mk(s)),
  querySelectorAll: (s) => s === 'dialog[open]' ? Object.values(els).filter(e => e.open && e.close) : [],
  createElement: mk, createElementNS: (ns, t) => mk(t), createDocumentFragment: () => mk('#frag'),
  addEventListener(t, f) { (docListeners[t] = docListeners[t] || []).push(f); },
};
const winListeners = {};
global.window = global;
global.self = global;
global.addEventListener = (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); };
global.scrollTo = () => {};
global.location = { search: START_SEARCH, pathname: '/jobstats' };
const setUrl = (u) => { const i = u.indexOf('?'); location.search = i < 0 ? '' : u.slice(i); };
const backs = [];
global.history = { state: null, replaceState(a, b, u) { this.state = a; setUrl(u); }, pushState(a, b, u) { this.state = a; setUrl(u); }, back() { backs.push(location.search); } };
const fetches = [];
global.fetch = (url) => new Promise((resolve) => fetches.push({ url, resolve }));
const scatterCalls = [];
global.JobstatsCore = require(CORE);
const scatterOpts = [];
global.JobstatsScatter = { render(c, rows, opts) { scatterOpts.push(opts); scatterCalls.push(rows.length); c.replaceChildren(mk('svg')); return { redraw() {} }; } };
const flush = () => new Promise((r) => setImmediate(r));
async function respond(body, status) {
  status = status || 200;
  fetches[fetches.length - 1].resolve({ status, ok: status < 400, statusText: 'x', headers: { get: () => null },
                                        json: async () => body });
  await flush(); await flush();
}
const $ = (s) => document.querySelector(s);
const text = (e) => (typeof e === 'string' ? e : (e.textContent || '') + e.children.map(text).join(''));
const fire = (e, type = 'click') => e.listeners[type].forEach(f => f({target: e}));
const details = () => {
  $('#js-details').showModal = () => {};
  fire($('#js-stats').children.find(x => x.tag === 'button'));
  return text($('#js-range-counts'));
};
const bodyRows = () => $('#js-jobs').tBodies[0].children.flatMap((c) => (c.tag === '#frag' ? c.children : [c])).length;
const click = (sel, v) => $(sel).listeners.click.forEach((f) => f({ target: { closest: () => ({ dataset: { v } }) } }));
const reset = () => $('#js-reset').listeners.click.forEach((f) => f({}));
const popstate = () => winListeners.popstate.forEach((f) => f({}));
const payload = (gpuOnly, extra) => Object.assign({ jobs: gpuOnly ? data.gpu : data.all,
  counts: { ok: 1, short: 0, none: 0, missing: 2, invalid: 0, other: 0, not_started: gpuOnly ? 0 : 1 },
  generated_at: NOW_MS, truncated: false, total: (gpuOnly ? data.gpu : data.all).length, gpu_only: gpuOnly }, extra || {});
"""


def run_page(body, search="", storage=None):
    """Load jobstats.js on the stub page at `?search`, then run async `body`; it returns the result."""
    rows = explorer_rows()
    data = {"all": rows, "gpu": [r for r in rows if r["alloc_gpus"] > 0]}
    data["storage"] = storage or {}
    script = (PAGE_STUB.replace("START_SEARCH", json.dumps(search))
              .replace("CORE", json.dumps(str(STATIC / "jobstats-core.js")))
              .replace("NOW_MS", str(NOW_S * 1000)) +
              "const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "global.localStorage = {getItem(k) {return data.storage[k] ?? null;}, setItem(k,v) {data.storage[k] = v;}};"
              "if (data.storage === 'blocked') Object.defineProperty(global, 'localStorage', {get() {throw Error('blocked');}});"
              "require(%s); require(%s);"
              "(async function () { %s })().then((out) => process.stdout.write(JSON.stringify(out)),"
              " (e) => { console.error(e); process.exit(1); });") % (
                  json.dumps(str(STATIC / "jobstats-ui.js")), json.dumps(str(STATIC / "jobstats.js")), body)
    proc = subprocess.run([NODE, "-e", script], input=json.dumps(data), capture_output=True, text=True, timeout=30)
    if proc.returncode:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout), data


@unittest.skipUnless(NODE, "node not installed")
class JsPageGpuOnlyFetchTests(unittest.TestCase):
    """The whole page under Node: which fetch each GPU filter change makes and what is shown meanwhile."""

    def test_switch_to_gpu_only_refetches_and_renders(self):
        out, data = run_page(
            "const r = {}; r.urls = () => fetches.map((f) => f.url);"
            "r.first = fetches.map((f) => f.url); await respond(payload(false)); r.allRows = bodyRows();"
            "click('#js-gpus', '1'); r.afterClick = fetches.map((f) => f.url); r.pending = bodyRows();"
            "await respond(payload(true)); r.gpuRows = bodyRows(); r.stats = details();"
            "click('#js-gpus', '2-7'); r.afterNarrow = fetches.length;"
            "click('#js-gpus', '1'); popstate(); r.afterPop = fetches.length; r.popRows = bodyRows();"
            "reset(); r.afterReset = fetches.map((f) => f.url); r.resetRows = bodyRows();"
            "await respond(payload(false)); r.allStats = details();"
            "return [r.first, r.allRows, r.afterClick, r.pending, r.gpuRows, r.stats, r.afterNarrow, r.afterPop,"
            " r.popRows, r.afterReset, r.resetRows, r.allStats];")
        first, all_rows, after_click, pending, gpu_rows, stats, narrow, pop, pop_rows, after_reset, reset_rows, \
            all_stats = out
        self.assertEqual(len(first), 1)
        self.assertNotIn("gpus=", first[0])
        started_gpu = [r for r in data["gpu"] if not r["not_started"]]
        self.assertGreater(all_rows, len(started_gpu))
        self.assertEqual(len(after_click), 2, "all -> 1 must fetch GPU rows")
        self.assertTrue(after_click[1].endswith("&gpus=1"), after_click[1])
        self.assertEqual(pending, 0, "rows from 'all' stay on screen while the GPU fetch runs")
        one_gpu = [r for r in started_gpu if r["alloc_gpus"] == 1]
        self.assertGreater(len(one_gpu), 0)
        self.assertEqual(gpu_rows, len(one_gpu), "GPU-only response is not rendered")
        self.assertIn(" GPU jobs", stats)
        self.assertNotIn("never started", stats)
        self.assertEqual(narrow, 2, "1 -> 2-7 must reuse the GPU rows")
        self.assertEqual(pop, 2, "back/forward with matching data must not refetch")
        self.assertGreater(pop_rows, 0)
        self.assertEqual(len(after_reset), 3, "Reset from a GPU-only filter must fetch all rows")
        self.assertNotIn("gpus=", after_reset[2])
        self.assertEqual(reset_rows, 0)
        self.assertIn("never started 1", all_stats)
        self.assertNotIn(" GPU jobs", all_stats)

    def test_truncation_text_follows_response(self):
        out, _ = run_page(
            "await respond(payload(true, { truncated: true, total: 9999, gpu_only: false }));"
            "const a = text($('#js-msg'));"
            "$('#js-reload').listeners.click.forEach((f) => f({}));"
            "await respond(payload(true, { truncated: true, total: 9999 }));"
            "return [fetches[0].url, a, text($('#js-msg'))];", search="?gpus=1")
        url, older_server, gpu_server = out
        self.assertTrue(url.endswith("&gpus=1"), url)
        self.assertIn(" jobs in this range", older_server)
        self.assertNotIn("GPU jobs", older_server)
        self.assertIn(" GPU jobs in this range", gpu_server)

    def test_scatter_cleared_when_data_changes(self):
        out, _ = run_page(
            "await respond(payload(false)); const drawn = $('#js-scatter-wrap').children.length;"
            "click('#js-gpus', '1'); const pending = $('#js-scatter-wrap').children.length;"
            "await respond({ error: 'boom' }, 500); const failed = $('#js-scatter-wrap').children.length;"
            "return [scatterCalls.length, drawn, pending, failed, text($('#js-msg'))];", search="?view=scatter")
        calls, drawn, pending, failed, msg = out
        self.assertEqual(calls, 1)
        self.assertEqual(drawn, 1)
        self.assertEqual(pending, 0, "scatter from 'all' stays on screen while the GPU fetch runs")
        self.assertEqual(failed, 0)
        self.assertIn("Request failed (500)", msg)


@unittest.skipUnless(NODE, "node not installed")
class JsScatterReviewFixTests(unittest.TestCase):
    """Final-review fixes: pointer scaling and hover cost."""
    render = JsScatterRenderTests.render

    def test_click_scales_to_drawn_size(self):
        # laid out at 600 px wide; the canvas is later shown at 300 px without a resize event
        rows = [sc_row("only", gpu_pct=80, sm=50)]
        body = ("const cv = byTag(c, 'canvas')[0]; const a = arcs[0].a; const got = [];"
                "self.__open = (r) => got.push(r.jobid);"
                "cv.getBoundingClientRect = () => ({left: 0, top: 0, width: 300, height: cv.__h / 2});"
                "cv.__h = Number(cv.style.height.replace('px', ''));"
                "cv.listeners.click.forEach(f => f({clientX: a[0] / 2, clientY: a[1] / 2}));"
                "return got;")
        self.assertEqual(self.render(rows, body, {"size": "equal"}), ["only"])

    def test_hover_does_not_redraw_every_dot(self):
        rows = [sc_row(str(i), gpu_pct=i % 100, sm=(i * 7) % 100) for i in range(300)]
        body = ("global.requestAnimationFrame = (f) => f();"
                "const cv = byTag(c, 'canvas')[0]; const a = arcs[0].a; const before = arcs.length;"
                "const hh = Number(cv.style.height.replace('px', ''));"
                "cv.getBoundingClientRect = () => ({left: 0, top: 0, width: 600, height: hh});"
                "cv.listeners.pointermove.forEach(f => f({clientX: a[0], clientY: a[1]}));"
                "const after = __calls.filter(x => x.m === 'arc').length;"
                "return {before, added: after - before, put: __calls.filter(x => x.m === 'putImageData').length};")
        out = self.render(rows, body, {"size": "equal"})
        self.assertEqual(out["before"], 300)
        self.assertEqual(out["added"], 1)      # only the highlight ring
        self.assertEqual(out["put"], 1)


def cmp_job(jobid, points, span=600, gpus=2, seen=None, **kw):
    j = {"jobid": jobid, "submit": 1793000000, "running": False, "span_s": span, "gpus_expected": gpus,
         "gpus_seen": gpus if seen is None else seen, "points": points, "error": None,
         "row": {"key": jobid + "@1793000000", "jobid": jobid, "submit": 1793000000, "user": "alice", "name": "n" + jobid,
                 "state": "COMPLETED", "alloc_gpus": gpus, "elapsed_s": span, "gpu_pct": 50, "sm": 40}}
    j.update(kw)
    return j


def cmp_body(jobs, step=60, agg="avg", requested=None):
    return {"step_s": step, "requested_step": requested, "coarsened": False, "agg": agg, "max_points": 5000,
            "span_s": max(j["span_s"] for j in jobs), "jobs": jobs}


@unittest.skipUnless(NODE, "node not installed")
class JsCompareCoreTests(unittest.TestCase):
    def test_limit_matches_server(self):
        self.assertEqual(run_js("return core.COMPARE_MAX;", {}), jw.COMPARE_MAX)

    def test_block_and_toggle(self):
        rows = [{"key": f"{i}@9", "jobid": str(i), "submit": 9, "name": f"j{i}", "alloc_gpus": 1, "not_started": False}
                for i in range(5)]
        rows += [dict(rows[0], key="c@9", alloc_gpus=0), dict(rows[0], key="p@9", not_started=True)]
        out = run_js("let p = []; const n = []; for (const r of data) { p = core.compareToggle(p, r); n.push(p.length); }"
                     "const off = core.compareToggle(p, data[1]).map(x => x.key);"
                     "return [n, p[0], off, data.map(core.compareBlock)];", rows)
        self.assertEqual(out[0], [1, 2, 3, 4, 4, 4, 4])
        self.assertEqual(out[1], {"key": "0@9", "jobid": "0", "submit": 9, "name": "j0"})
        self.assertEqual(out[2], ["0@9", "2@9", "3@9"])
        self.assertEqual(out[3][:5], [None] * 5)
        self.assertEqual(out[3][5:], ["No GPU allocated", "The job never started"])

    def test_url_round_trip_and_bad_urls(self):
        out = run_js("return data.map(core.parseCompare).concat("
                     "core.compareSearch([{jobid: '7_1', submit: 5}, {jobid: '8', submit: 6}], '60', 'max'));",
                     ["?view=jobs", "?compare=7_1@5,8@6&step=60&agg=max", "?compare=7_1%405%2C8%406&step=9&agg=x",
                      "?compare=1@5", "?compare=1@5,1@5", "?compare=1@5,2", "?compare=1@5,2@5,3@5,4@5,5@5"])
        self.assertIsNone(out[0])
        jobs = [{"jobid": "7_1", "submit": 5}, {"jobid": "8", "submit": 6}]
        self.assertEqual(out[1], {"jobs": jobs, "step": "60", "agg": "max"})
        self.assertEqual(out[2], {"jobs": jobs, "step": "auto", "agg": "avg"})
        for bad in out[3:7]:
            self.assertIn("2 to 4", bad["error"])
        self.assertEqual(out[7], "?compare=7_1@5,8@6&step=60&agg=max")

    def test_segments_break_at_gaps(self):
        pts = [[0, 1, 1, 1, 1], [60, 1, 1, 1, 1], [210, 1, 1, 1, 1], [361, 1, 1, 1, 1]]
        out = run_js("return core.compareSegments(data, 60).map(s => s.map(p => p[0]));", pts)
        self.assertEqual(out, [[0, 60, 210], [361]])        # 150 s is 2.5 steps, still joined; 151 s is not
        self.assertEqual(run_js("return core.compareSegments([], 60);", {}), [])

    def test_missing_gpu_spans(self):
        def pts(counts):
            return [[60 * (i + 1), 1, 1, 1, n] for i, n in enumerate(counts)]
        out = run_js("return data.map(p => core.compareMissing(p, 2, 60));",
                     [pts([2, 2, 2]), pts([1, 2, 1, 1, 2, 1]), pts([1, 1])])
        self.assertEqual(out, [[], [[120, 240]], [[0, 120]]])  # uneven first and last points are exempt

    def test_readout(self):
        pts = [[60, 41.24, 12, 63.5, 8], [120, 40, 40, 40, 7], [600, 1, 1, 1, 8]]
        jobs = [cmp_job("1", pts, gpus=8), cmp_job("2", pts[:2], gpus=8, running=True),
                cmp_job("3", [[60, 5, 5, 5, 1]], gpus=1)]
        out = run_js("const ax = core.tsTimeAxis(900); const r = (j, t) => core.compareReadout(j, t, 60, ax);"
                     "return [r(data[0], 62), r(data[0], 130), r(data[0], 300), r(data[0], 700), r(data[1], 700), r(data[2], 60)];",
                     jobs)
        self.assertEqual(out, ["1.00 min: mean 41.2 %, GPUs 12.0 % to 63.5 %, 8 of 8 reporting",
                               "2.00 min: mean 40.0 %, GPUs 40.0 % to 40.0 %, 7 of 8 reporting",
                               "5.00 min: no samples", "11.67 min: ended",
                               "11.67 min: no data yet (running)", "1.00 min: 5.0 %"])

    def test_notes(self):
        full = [[60 * i, 1, 1, 1, 2] for i in range(1, 31)]
        hole = [p[:4] + [1 if p[0] == 600 else 2] for p in full]
        out = run_js("return data.map(d => core.compareNotes(d[0], d[1]));",
                     [[cmp_job("1", full), 60], [cmp_job("1", hole, running=True), 60],
                      [cmp_job("1", full[:3]), 300], [cmp_job("1", full[:3]), 30], [cmp_job("1", full, seen=1), 60]])
        self.assertEqual(out[0], [])
        self.assertEqual(out[1], ["running", "some GPUs missing for part of the run"])
        self.assertEqual(out[2], ["only 3 points at this step; pick a finer resolution or open the job page"])
        self.assertEqual(out[3], ["only 3 points"])
        self.assertEqual(out[4], ["1 of 2 GPUs reported"])


@unittest.skipUnless(NODE, "node not installed")
class JsCompareChartTests(unittest.TestCase):
    def render(self, body, js):
        script = (STUB_DOM + "global.requestAnimationFrame = f => { f(); return 1; }; global.cancelAnimationFrame = () => {};"
                  "self.JobstatsCore = core; require(%s);"
                  "const all = (e, t) => (e.tag === t ? [e] : []).concat(...(e.children || []).map(k => all(k, t)));"
                  "const txt = e => (typeof e === 'string' ? e : (e.textContent || '') + (e.children || []).map(txt).join(' '));"
                  "const cls = (e, c) => (e.classList && (e.classList.set.has(c) || (e.attrs.class || '').split(' ').includes(c)) ? [e] : []).concat(...(e.children || []).map(k => cls(k, c)));"
                  "const box = mk('div'); box.clientWidth = 800; const h = self.JobstatsCompare.render(box, data);"
                  "const cards = box.children; %s") % (json.dumps(str(STATIC / "jobstats-compare.js")), js)
        return run_js(script, body)

    BODY = cmp_body([cmp_job("1", [[60, 50, 20, 80, 2], [120, 50, 20, 80, 1], [600, 0, 0, 0, 2]]),
                     cmp_job("2", [[60, 100, 100, 100, 1], [300, 100, 100, 100, 1]], span=300, gpus=1),
                     cmp_job("3", [], seen=0), cmp_job("4", [], error="job not found", row=None)])

    def test_shared_axes_bands_and_empty_jobs(self):
        out = self.render(self.BODY,
                          "return {n: cards.length, lines: cards.map(c => cls(c, 'js-cmp-line').map(p => p.attrs.d)),"
                          "bands: cards.map(c => cls(c, 'js-cmp-band').length), miss: cards.map(c => cls(c, 'js-cmp-miss').length),"
                          "text: cards.map(txt)};")
        self.assertEqual(out["n"], 4)
        self.assertEqual(out["lines"][0][0].count("M"), 2)              # the 480 s gap breaks the line
        self.assertEqual(out["bands"], [2, 0, 0, 0])                    # one per segment; none for one GPU
        self.assertEqual(out["miss"], [1, 0, 0, 0])
        x = [float(d.split("M")[1].split(" ")[0]) for d in (out["lines"][0][0], out["lines"][1][0])]
        self.assertEqual(x[0], x[1])                                    # 60 s sits at the same x in both
        self.assertIn("No SM data for this job", out["text"][2])
        self.assertIn("job not found", out["text"][3])
        self.assertNotIn("No SM data", out["text"][3])

    def test_hover_moves_every_crosshair(self):
        out = self.render(self.BODY,
                          "const s = all(cards[0], 'svg')[0]; s.getBoundingClientRect = () => ({left: 0, top: 0, width: 800, height: 100});"
                          "s.listeners.pointermove.forEach(f => f({clientX: 700, clientY: 5}));"
                          "const read = cards.map(c => cls(c, 'js-cmp-read').map(txt));"
                          "const vis = cards.map(c => cls(c, 'js-ts-cross').map(l => [l.attrs.visibility, l.attrs.x1]));"
                          "s.listeners.pointerleave.forEach(f => f({}));"
                          "return [read, vis, cards.map(c => cls(c, 'js-ts-cross').map(l => l.attrs.visibility))];")
        read, vis, after = out
        self.assertIn("ended", read[1][0])
        self.assertEqual(vis[0], vis[1])
        self.assertEqual(vis[0][0][0], "visible")
        self.assertEqual(after[:2], [["hidden"], ["hidden"]])

    def test_x_range_ignores_jobs_without_points(self):
        js = "return cls(cards[0], 'js-cmp-line').map(p => p.attrs.d);"
        jobs = self.BODY["jobs"]
        alone = self.render(cmp_body(jobs[:2]), js)
        self.assertEqual(self.render(cmp_body(jobs[:2] + [cmp_job("9", [], span=400000, seen=0)]), js), alone)
        self.assertEqual(self.render(cmp_body([cmp_job("9", [], seen=0)]), "return cards.length;"), 1)

    def test_isolated_points_are_dots(self):
        # BODY job 1: 60 and 120 s join, 600 s stands alone; job 2: 60 and 300 s both stand alone
        out = self.render(self.BODY, "return cards.map(c => cls(c, 'js-cmp-dot').length);")
        self.assertEqual(out, [1, 2, 0, 0])

    def test_peak_is_named(self):
        cards = self.render(dict(self.BODY, agg="max"), "return cards.map(txt);")
        self.assertNotIn("band from", " ".join(cards))
        text, _ = run_page(CMP_PAGE + "press(find($('#js-compareview'), 'button').find(x => text(x) === 'Draw'));"
                           "await respond(" + json.dumps(dict(self.BODY, agg="max")) + "); return text($('#js-compareview'));",
                           "?compare=1@5,2@6&step=60&agg=max")
        self.assertEqual(text.count("mean of per-GPU peaks"), 1)
        self.assertEqual(text.count("band"), 1)


CMP_PAGE = (
    "const tick = (key, on) => docListeners.change.forEach(f => f({target: {checked: on, dataset: {pick: key},"
    " matches: (s) => s === 'input[data-pick]'}}));"
    "const press = (e) => e.listeners.click.forEach(f => f({preventDefault() {}, target: {closest: () => null}}));"
    "const find = (e, t) => (typeof e === 'string' ? [] : (e.tag === t ? [e] : []).concat(...e.children.map(k => find(k, t))));"
    "const drawn = []; global.JobstatsCompare = {render(c, b) { drawn.push(b.jobs.length); return {redraw() {}}; }};"
    "const cmpUrls = () => fetches.map(f => f.url).filter(u => u.includes('/compare?'));"
    "const list = () => payload(false, {timeseries: true});"
)


@unittest.skipUnless(NODE, "node not installed")
class JsComparePageTests(unittest.TestCase):
    """Ticks, the Compare button, routing and Back, on the whole page under Node."""

    def keys(self):
        return [r["key"] for r in explorer_rows() if r["alloc_gpus"] > 0 and not r["not_started"]][:2]

    def run_cmp(self, body, search=""):
        a, b = self.keys()
        resp = cmp_body([cmp_job(k.split("@")[0], [[60, 1, 1, 1, 2]]) for k in (a, b)])
        return run_page(CMP_PAGE + f"const A = {json.dumps(a)}, B = {json.dumps(b)}, RESP = {json.dumps(resp)};" + body, search)[0]

    def test_only_the_button_fetches_and_back_keeps_ticks(self):
        out = self.run_cmp(
            "await respond(list()); const bar = $('#js-cmpbar'); const r = {hidden0: bar.hidden};"
            "tick(A, true); r.one = [bar.hidden, $('#js-cmp-go').disabled]; tick(B, true); r.two = $('#js-cmp-go').disabled;"
            "r.before = cmpUrls().length; press($('#js-cmp-go')); r.urls = cmpUrls(); r.search = location.search;"
            "r.main = $('#js-main').hidden; await respond(RESP); r.drawn = drawn.slice();"
            "const total = fetches.length; setUrl('/jobstats?job=1&submit=1793000000'); popstate();"
            "setUrl('/jobstats' + r.search); popstate(); r.redrawn = drawn.slice(); r.urlsAfter = cmpUrls().length;"
            "setUrl('/jobstats'); popstate(); r.chips = $('#js-cmp-chips').children.length; r.back = [$('#js-main').hidden, $('#js-compareview').hidden];"
            "reset(); r.afterReset = $('#js-cmp-chips').children.length; press($('#js-cmp-clear')); r.cleared = bar.hidden; return r;")
        a, b = self.keys()
        self.assertTrue(out["hidden0"])
        self.assertEqual((out["one"], out["two"], out["before"]), ([False, True], False, 0))
        self.assertEqual(out["urls"], [f"api/jobstats/compare?jobs={a},{b}&step=auto&agg=avg"])
        self.assertEqual(out["search"], f"?compare={a},{b}&step=auto&agg=avg")
        self.assertTrue(out["main"])
        self.assertEqual(out["drawn"], [2])
        self.assertEqual(out["redrawn"], [2, 2], "Back to the comparison must redraw from memory")
        self.assertEqual(out["urlsAfter"], 1)
        self.assertEqual((out["chips"], out["back"], out["afterReset"], out["cleared"]), (2, [False, True], 2, True))

    def test_opening_the_url_fetches_nothing_until_draw(self):
        a, b = self.keys()
        out = self.run_cmp(
            "const n = fetches.length; const v = $('#js-compareview'); const t = text(v);"
            "const go = find(v, 'button').find(x => text(x) === 'Draw'); press(go); return [n, t, cmpUrls()];",
            f"?compare={a},{b}&step=300&agg=max")
        self.assertEqual(out[0], 0)
        self.assertIn(a.split("@")[0], out[1])
        self.assertEqual(out[2], [f"api/jobstats/compare?jobs={a},{b}&step=300&agg=max"])

    def test_late_response_is_dropped(self):
        a, b = self.keys()
        out = self.run_cmp(
            "const go = find($('#js-compareview'), 'button').find(x => text(x) === 'Draw'); press(go);"
            "const late = fetches[0]; setUrl('/jobstats'); popstate();"
            "late.resolve({status: 200, ok: true, headers: {get: () => null}, json: async () => RESP}); await flush(); await flush();"
            "return [drawn.length, location.search];", f"?compare={a},{b}")
        self.assertEqual(out, [0, ""])

    def test_bad_url_and_server_error_are_shown(self):
        a, b = self.keys()
        self.assertIn("2 to 4", self.run_cmp("return text($('#js-compareview'));", "?compare=1@5"))
        out = self.run_cmp("const v = $('#js-compareview'); press(find(v, 'button').find(x => text(x) === 'Draw'));"
                           "await respond({error: 'Prometheus unreachable'}, 503); return [text(v), drawn.length];",
                           f"?compare={a},{b}")
        self.assertIn("Prometheus unreachable", out[0])
        self.assertEqual(out[1], 0)

    def test_back_link_survives_back_then_forward(self):
        out = self.run_cmp(
            "await respond(list()); tick(A, true); tick(B, true); press($('#js-cmp-go')); await respond(RESP);"
            "const url = location.search, state = history.state;"
            "history.state = null; setUrl('/jobstats'); popstate();"                  # Back
            "history.state = state; setUrl('/jobstats' + url); popstate();"            # Forward
            "let stopped = false; const back = find($('#js-compareview'), 'a')[0];"
            "back.listeners.click.forEach(f => f({preventDefault() { stopped = true; }})); return [stopped, backs.length];")
        self.assertEqual(out, [True, 1])

    def test_boxes_follow_ticks_filters_and_the_cap(self):
        out = self.run_cmp(
            "const boxes = () => find($('#js-jobs').tBodies[0], 'input');"
            "const on = () => boxes().filter(b => b.checked).map(b => b.attrs['data-pick']);"
            "const open = () => boxes().filter(b => !('disabled' in b.attrs)).length;"
            "await respond(list()); const free = boxes().filter(b => !('disabled' in b.attrs)).map(b => b.attrs['data-pick']);"
            "tick(A, true); tick(B, true); click('#js-gpus', 'all'); const two = on();"
            "click('#js-range', '30d'); await respond(list()); const range = on();"
            "free.filter(k => k !== A && k !== B).slice(0, 2).forEach(k => tick(k, true)); click('#js-gpus', 'all');"
            "return [free.length, two, range, on().length, open()];")
        self.assertGreater(out[0], 4)
        self.assertEqual(sorted(out[1]), sorted(self.keys()))
        self.assertEqual(sorted(out[2]), sorted(self.keys()))
        self.assertEqual(out[3:], [4, 4])          # at the cap only the ticked boxes stay enabled

    def test_no_checkboxes_without_prometheus(self):
        out = self.run_cmp("const boxes = () => find($('#js-jobs').tBodies[0], 'input').length;"
                           "await respond(payload(false)); const off = boxes(); $('#js-reload').listeners.click.forEach(f => f({}));"
                           "await respond(list()); return [off, boxes()];")
        self.assertEqual(out[0], 0)
        self.assertGreater(out[1], 1)


UI_PAGE = r"""
let nextId = 100;
const demo = (user, name = 'demo-train_7', hours = 2, state = 'COMPLETED') =>
  ({jobid: String(++nextId), key: nextId+'@1793400000', submit: 1793400000, nodes: ['demo-node'],
    name, user, state, alloc_gpus: 1, gpu_hours: hours, elapsed_s: hours * 3600,
    summary_state: hours * 3600 < 60 ? 'short' : 'missing', gpu_pct: null, end: 1793403700});
const show = (jobs, extra) => respond(payload(false, {timeseries: true, jobs, ...extra}));
const heads = (view = 'jobs') => $('#js-' + view).tHead.rows[0].children.map(c => text(c).replace(/[▲▼]/g, ''));
const body = $('#js-groups').tBodies[0];
const rows = () => body.children.flatMap(c => c.tag === '#frag' ? c.children : [c]);
const toggle = tr => body.listeners.click.forEach(f => f({target: {closest: s => s === 'tr.js-grow-row' ? tr : null}}));
const pickColumn = key => {
  $('#js-picker').showModal = () => {};
  fire($('#js-columns'));
  const box = $('#js-choices').children.map(l => l.children[0]).find(b => b.attrs.value === key);
  box.checked = !box.checked;
  fire(box, 'change');
};
"""


@unittest.skipUnless(NODE, "node not installed")
class JsRedesignTests(unittest.TestCase):
    jobs = ["", "Job ID", "Name", "User", "State", "End", "Elapsed", "GPUs", "GPU-h", "GPU %", "SM"]
    groups = ["Group", "User", "Jobs", "GPU-h", "Share", "GPU %", "Inactive GPU-h", "TC"]

    def page(self, body, search="", storage=None):
        return run_page(UI_PAGE + body, search, storage)[0]

    def test_default_columns_and_missing_duty_reason(self):
        jobs, groups, title = self.page(
            "await show([demo('alice','demo',0.01)]); const j = heads();"
            "const title = $('#js-jobs').tBodies[0].children[0].children[0].children[9].attrs.title;"
            "click('#js-view','groups'); return [j, heads('groups'), title];")
        self.assertEqual(jobs, self.jobs)
        self.assertEqual(groups, self.groups)
        self.assertIn("under 60", title)

    def test_two_pickers_save_and_restore(self):
        saved = self.page("await show([]); pickColumn('nodes'); click('#js-view','groups'); pickColumn('sm'); return data.storage;")
        self.assertEqual(len(saved), 2)
        out = self.page("await show([]); click('#js-view','groups'); return [heads(), heads('groups')];", storage=saved)
        self.assertIn("Node", out[0])
        self.assertIn("SM", out[1])

    def test_corrupt_blocked_and_unknown_columns(self):
        key = "jobstats.columns.jobs"
        for store in ("blocked", {key: "["}, {key: "{}"}, {key: '[1]'}):
            self.assertEqual(self.page("await show([]); return heads();", storage=store), self.jobs)
        self.assertIn("Node", self.page("await show([]); pickColumn('nodes'); return heads();", storage="blocked"))
        self.assertEqual(self.page("await show([]); return heads();", storage={key: '["gone","nodes"]'}),
                         ["", "Job ID", "End", "Node"])

    def test_unknown_only_and_empty_choices_are_different(self):
        check = "await show([]); click('#js-view','groups'); return [heads(), heads('groups')];"
        for value, expected in [('["nope"]', [self.jobs, self.groups]),
                                ('[]', [["", "Job ID", "End"], ["Group", "User", "GPU-h"]])]:
            store = {"jobstats.columns.jobs": value, "jobstats.columns.groups": value}
            self.assertEqual(self.page(check, storage=store), expected)
        saved = self.page("await show([]); pickColumn('nodes'); return data.storage;",
                          "?sort=jobid", {"jobstats.columns.jobs": '["nodes"]'})
        self.assertEqual(self.page("await show([]); return heads();", "?sort=jobid", saved), ["", "Job ID"])

    def test_drawer_close_focus_after_render(self):
        out = self.page(
            "await show([demo('alice')]); const result = [];"
            "for (const [id, opener] of [['#js-filter-panel','#js-filters'],['#js-picker','#js-columns'],"
            " ['#js-details','#js-stats button']]) {"
            " const panel = $(id); panel.showModal = () => { panel.open = true; };"
            " fire($(opener)); click('#js-mingh','1'); panel.open = false; fire(panel,'close');"
            " result.push(document.activeElement === $(opener)); } return result;")
        self.assertEqual(out, [True, True, True])

    def test_history_moves_close_an_open_drawer(self):
        out = self.page(
            "await show([demo('alice')]); const result = [];"
            "for (const [id, opener] of [['#js-filter-panel','#js-filters'],['#js-picker','#js-columns'],"
            " ['#js-details','#js-stats button']]) {"
            " const panel = $(id); panel.showModal = () => { panel.open = true; };"
            " panel.close = () => { panel.open = false; };"
            " for (const url of ['?job=101','?compare=1@5,2@6','?view=groups']) {"
            "  location.search = ''; popstate(); fire($(opener)); const was = panel.open;"
            "  location.search = url; popstate(); result.push([was,panel.open]); } } return result;")
        self.assertEqual(out, [[True, False]] * 9)

    def test_plot_options_close_on_escape_and_outside_press(self):
        out = self.page(
            "await show([]); const box = $('.js-options'), inside = mk('button'); box.append(inside);"
            "const send = (type, e) => (docListeners[type] || []).forEach(f => f(e)); const result = [];"
            "box.open = true; send('pointerdown',{target:inside}); result.push(box.open);"
            "send('keydown',{key:'a',target:inside}); result.push(box.open);"
            "send('pointerdown',{target:mk('main')}); result.push(box.open);"
            "box.open = true; inside.focus(); send('keydown',{key:'Escape',target:inside});"
            "result.push(box.open, document.activeElement === $('.js-options summary')); return result;",
            "?view=scatter")
        self.assertEqual(out, [True, True, False, False, True])

    def test_sacct_time_shows_only_with_its_rows(self):
        out = self.page(
            "const slot = $('#js-updated'), d = payload(false); const state = () => [text(slot) !== '', bodyRows() > 0];"
            "await respond({...d, stale:true, sacct_at:d.generated_at - 180000}); const result = [state()];"
            "click('#js-range','30d'); result.push(state(), slot.className); await respond({error:'demo'},500);"
            "result.push(state()); click('#js-range','7d'); result.push(state());"
            "await respond({error:'demo'},500); result.push(state()); return result;")
        self.assertEqual(out, [[True, True], [False, False], "last-updated", [False, False], [True, True], [True, True]])

    def test_details_counts_have_separators(self):
        out = self.page("await show([], {counts:{ok:18936,short:12122,none:4927,missing:1000,invalid:0,other:0,"
                        "not_started:2345}}); return details();")
        for count in ("18,936", "12,122", "4,927", "1,000", "2,345"):
            self.assertIn(count, out)

    def test_mixed_groups_sort_by_most_frequent_user(self):
        out = self.page(
            "await show([demo('bob','demo-a'),demo('alice','demo-a'),demo('bob','demo-a'),"
            " demo('bob','demo-b'),demo('alice','demo-b'),demo('alice','demo-c',6)]);"
            "return rows().map(r => text(r.children[0]).slice(2));", "?view=groups&gsort=users&gdir=asc")
        self.assertEqual(out, ["demo-c", "demo-b", "demo-a"])

    def test_frame_and_message_severity(self):
        out = self.page(
            "const box = $('#js-jobs-wrap'), msg = $('#js-msg'); const first = box.hidden;"
            "await show([demo('alice')],{truncated:true,total:20}); const warn = [box.hidden,msg.className];"
            "click('#js-range','30d'); const pending = box.hidden; await respond({error:'demo'},500);"
            "return [first,warn,pending,box.hidden,msg.className];")
        self.assertEqual(out, [True, [False, "js-msg warn"], True, True, "js-msg bad"])

    def test_missing_duty_keeps_number_slot(self):
        out = self.page(
            "await show([demo('alice'), {...demo('bob'),summary_state:'ok',gpu_pct:60}]);"
            "return $('#js-jobs').tBodies[0].children[0].children.map(r => {"
            " const slot = r.children[9].children[0].children[0]; return [slot.className,text(slot)]; });")
        self.assertCountEqual(out, [["js-bv", "—"], ["js-bv", "60.0%"]])

    def test_remove_column_rechecks_width_before_expanding_names(self):
        widths = self.page(
            "const box = $('#js-jobs-wrap'), table = $('#js-jobs'); let wide = false;"
            "box.clientWidth = 1000;"
            "box.classList.toggle = (key,on) => { if (key === 'js-wide') wide = on; };"
            "box.classList.remove = key => { if (key === 'js-wide') wide = false; };"
            "Object.defineProperty(table,'offsetWidth',{get: () => 1000 + (wide ? 130 : 0) +"
            " (heads().includes('Node') ? 100 : 0)});"
            "await show([demo('alice')]); const initial = wide; pickColumn('nodes');"
            "const added = wide; pickColumn('nodes'); return [initial,added,wide];")
        self.assertEqual(widths, [False, True, False])

    def test_job_source_note(self):
        note = self.page("await respond({job:{...demo('alice'),summary_state:'ok'},timeseries:true});"
                         "return text($('#js-jobview'));", "?job=101")
        self.assertIn("Time series come from Prometheus", note)

    def test_sort_reveals_without_saving(self):
        out = self.page("await show([]); const j = heads(); pickColumn('dram'); click('#js-view','groups');"
                        "const g = heads('groups'); pickColumn('failed'); return [j,g,data.storage];", "?sort=tc&gsort=sm")
        self.assertIn("TC", out[0])
        self.assertIn("SM", out[1])
        self.assertNotIn("tc", json.loads(out[2]["jobstats.columns.jobs"]))
        self.assertNotIn("sm", json.loads(out[2]["jobstats.columns.groups"]))

    def test_per_user_labels_toggle_and_scatter(self):
        out = self.page(
            "await show([demo('alice'), demo('bob')]); const initial = rows().map(text);"
            "toggle(rows()[1]); const expanded = rows().map(text); toggle(rows()[1]); const closed = rows().length;"
            "click('#js-view','scatter'); const url = location.search; popstate(); click('#js-view','groups');"
            "$('#js-per').checked = false; fire($('#js-per'),'change');"
            "return [initial, expanded, closed, url, scatterOpts[0].perUser, location.search, rows().map(text)];",
            "?view=groups&per=1&by=family")
        initial, expanded, closed, url, per, after, merged = out
        self.assertEqual(len(initial), 2)
        for row, user in zip(initial, ["alice", "bob"]):
            self.assertEqual(row.count("demo-train_7"), 1)
            self.assertIn(user, row)
            self.assertNotIn("\x1f", row)
        self.assertEqual(len(expanded), 3)
        self.assertIn("bob", expanded[2])
        self.assertIn("Coverage", expanded[2])
        self.assertEqual(closed, 2)
        self.assertIn("per=1", url)
        self.assertTrue(per)
        self.assertNotIn("per=", after)
        self.assertEqual(len(merged), 1)
        self.assertIn("2 users", merged[0])

    def test_groups_open_on_name_family(self):
        start = ("await show([demo('alice','demo-1',5),demo('alice','demo-2',5)]); const n = rows().length;")
        self.assertEqual(self.page(start + "return [n, location.search];", "?view=groups"), [1, "?view=groups"])
        out = self.page(start + "click('#js-by','name'); return [n, rows().length, location.search];", "?view=groups")
        self.assertEqual(out, [1, 2, "?view=groups&by=name"])
        self.assertEqual(self.page(start + "return n;", "?view=groups&by=name"), 2)

    def test_fold_only_small_family_tail(self):
        start = ("await show([demo('alice','demo-a',1),demo('alice','demo-b',0.5),demo('alice','demo-c',0)]);")
        out = self.page(start + "const a = rows().map(text); fire(rows()[1].children[0].children[0]);"
                        "return [a, text(body), location.search];", "?view=groups&by=family")
        self.assertEqual(len(out[0]), 2)
        self.assertIn("2 smaller groups, 0.50 GPU-h", out[0][1])
        self.assertIn("demo-c", out[1])
        self.assertEqual(out[2], "?view=groups")
        for query in ("&by=name", "&by=array", "&by=family&gdir=asc", "&by=family&gsort=jobs"):
            self.assertEqual(self.page(start + "return rows().length;", "?view=groups" + query), 3)
        one = self.page(start + "return text(body);", "?view=groups&by=family&q=demo-b")
        self.assertIn("demo-b", one)
        self.assertNotIn("smaller groups", one)

    def test_more_button_names_the_folded_groups(self):
        out = self.page("const big = Array.from({length: 101}, (_, i) => demo('alice', 'demo-' + String.fromCharCode("
                        "97 + Math.floor(i / 26), 97 + i % 26), 5));"
                        "await show(big.concat(demo('alice','tiny-a',0.5), demo('alice','tiny-b',0.5)));"
                        "return text($('#js-more'));", "?view=groups&by=family")
        self.assertEqual(out, "Show 100 more groups (1 left, then 2 under 1 GPU-h)")

    def test_fold_button_keeps_focus_in_both_directions(self):
        out = self.page(
            "await show([demo('alice','demo-a',1),demo('alice','demo-b',0.5),demo('alice','demo-c',0)]);"
            "const button = () => rows()[1].children[0].children[0];"
            "const press = () => { button().focus(); fire(button());"
            " return [document.activeElement === button(),button().attrs['aria-expanded']]; };"
            "return [press(),press()];", "?view=groups&by=family")
        self.assertEqual(out, [[True, "true"], [True, "false"]])

    def test_share_before_search_and_truncation(self):
        out = self.page("await show([demo('alice'),demo('bob')], {truncated:true,total:99});"
                        "const h = $('#js-groups').tHead.rows[0].children[4];"
                        "return [text(h),h.attrs.title,text(rows()[0].children[4])];", "?view=groups&q=user:alice")
        self.assertIn("Share*", out[0])
        self.assertIn("truncated", out[1])
        self.assertEqual(float(out[2].strip("%")), 50)

    def test_failed_and_short_inline(self):
        line = self.page("await show([demo('alice','demo',2,'FAILED'),demo('bob','demo',0.01,'NODE_FAIL')]);"
                         "return text(rows()[0].children[2]);", "?view=groups")
        self.assertEqual(line, "2 · 2 failed · 1 short")

    def test_hidden_chips_remove_without_clearing_search(self):
        out = self.page("await show([]); const box = $('#js-active'); const labels = box.children.map(text);"
                        "for (const b of [...box.children]) fire(b); return [labels,location.search,box.children.length];",
                        "?gpus=1&mingh=10&metric=sm&below=40&above=5&q=demo")
        self.assertEqual(len(out[0]), 4)
        self.assertNotIn("demo", "".join(out[0]))
        self.assertIn("SM", "".join(out[0]))
        self.assertEqual(out[1:], ["?q=demo&metric=sm", 0])

    def test_chip_removal_focus_survives_refetch(self):
        out = self.page(
            "await show([]); const box = $('#js-active');"
            "const remove = i => { const b = box.children[i]; b.focus(); fire(b); };"
            "const index = () => box.children.indexOf(document.activeElement);"
            "remove(1); const middle = index(); remove(2); const last = index();"
            "remove(0); const pending = index(); await respond(payload(false)); const loaded = index();"
            "remove(0); return [middle,last,pending,loaded,document.activeElement === $('#js-filters')];",
            "?gpus=1&mingh=10&below=40&above=5")
        self.assertEqual(out, [1, 1, 0, 0, True])

    def test_stale_text_and_reload(self):
        out = self.page("const d = payload(false); const slot = $('#js-updated');"
                        "await respond({...d, stale:true, sacct_at:d.generated_at - 180000});"
                        "const old = [text(slot),slot.className]; fire($('#js-reload')); await respond(d);"
                        "return [...old,text(slot),slot.className,fetches.map(f=>f.url)];")
        self.assertRegex(out[0], r"^sacct at \d\d:\d\d:\d\d \(3 min old, could not refresh\)$")
        self.assertIn("bad", out[1])
        self.assertRegex(out[2], r"^sacct at \d\d:\d\d:\d\d$")
        self.assertNotIn("bad", out[3])
        self.assertNotIn("fresh=", out[4][0])
        self.assertIn("fresh=1", out[4][1])

    def test_over_requesting_ranks_by_hours_and_marks_low_tc(self):
        out = self.page(
            "const job = (name,h,tc) => ({...demo('alice',name,h), alloc_gpus:2, gpu_hours:2*h, summary_state:'ok',"
            " summary_gpus:2, low_duty_gpus:1, field_gpus:{tc:2}, tc});"
            "await show([job('demo-fast',1,2), job('demo-fast',1,2), job('demo-long',4,1)]);"
            "return rows().map(r => [text(r.children[0]),text(r.children[8]),r.children[7].className]);",
            "?view=groups&gsort=over_h")
        self.assertIn("demo-long", out[0][0])
        self.assertEqual([r[1] for r in out], ["4.00 / 1", "2.00 / 2"])
        self.assertIn("js-low-tc", out[0][2])
        self.assertNotIn("js-low-tc", out[1][2])

    def test_job_shortcut_only_with_series(self):
        for available in (True, False):
            text, count = self.page(
                "await respond({job:demo('alice'),timeseries:" + json.dumps(available) + "});"
                "return [text($('#js-jobview')),fetches.length];", "?job=101")
            self.assertEqual("Time series ↓" in text, available)
            self.assertEqual(count, 1)

    def test_group_work_per_keystroke(self):
        out = self.page(
            "let grouped=0, summed=0, cells=0; const C = JobstatsCore, group=C.groupRows, sum=C.totalGpuHours;"
            "C.groupRows = (...args) => { grouped++; return group(...args); };"
            "C.totalGpuHours = rows => { summed++; return sum(rows); };"
            "document.createElement = tag => { if(tag==='td') cells++; return mk(tag); };"
            "const name = i => 'demo-' + String.fromCharCode(97+i%26,97+Math.floor(i/26)%26);"
            "const jobs = Array.from({length:30000}, (_,i) => demo('alice',name(i),i<120?2:0.005));"
            "await show(jobs); cells=0; $('#js-q').value='demo'; fire($('#js-q'),'input');"
            "await new Promise(r=>setTimeout(r,180)); const first=cells; toggle(rows()[0]);"
            "return [grouped,summed,first];", "?view=groups&by=family")
        self.assertEqual(out[:2], [3, 1])
        self.assertEqual(out[2], 800)
