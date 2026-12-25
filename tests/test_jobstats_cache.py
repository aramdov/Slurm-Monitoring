"""Tests for the /api/jobstats/jobs row store: one full load, then small sacct queries. All data is made up.
Spec: docs/superpowers/specs/2026-12-25-jobstats-loading-design.md"""
import calendar
import gzip
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

os.environ["SLURM_DASHBOARD_DISABLE_RECORDER"] = "1"

import app as dashboard_app
import jobstats_web as jw
import test_jobstats_js as js
from test_jobstats_web import CPU_TRES, sacct_line, synth_line

T0 = 1793000000
DAY = 86400
MISSING, OK = "", synth_line().split(jw.SEP)[-1]


class Cluster:
    """A clock and a job table behind jw.run_capped. Answers -S/-E and -j the way sacct does."""

    def __init__(self):
        self.now, self.jobs, self.calls, self.fail, self.hook, self.extra = T0, {}, [], None, None, ""
        self.earlier = []           # runs of requeued jobs, oldest first; jobs holds each ID's newest record

    def add(self, jobid, start, end, submit=None, comment=MISSING, gpu=True, state=None, name="train",
            since=None):            # since: when sacct starts to show the record (its eligible time)
        self.jobs[str(jobid)] = dict(jobid=str(jobid), start=start, end=end, submit=submit or (start or T0) - 10,
                                     comment=comment, gpu=gpu, state=state, name=name)
        self.jobs[str(jobid)]["since"] = self.jobs[str(jobid)]["submit"] if since is None else since

    def requeue(self, jobid, at, submit=None, start=None, end=None, **kw):
        """End the job's current run at `at`; its next record has the same ID and, normally, a later submit time."""
        self.earlier.append(dict(self.jobs[str(jobid)], end=at, state="REQUEUED"))
        self.add(jobid, start, end, submit=at if submit is None else submit, **{"since": at, **kw})

    def line(self, j):
        kw = {} if j["gpu"] else {"tres": CPU_TRES}
        begun, open_ = j["start"] is not None, j["end"] is None
        state = j["state"] or ("PENDING" if not begun else "RUNNING" if open_ else "COMPLETED")
        elapsed = (self.now if open_ else j["end"]) - j["start"] if begun else 0
        return sacct_line(jobid=j["jobid"], state=state, elapsed=str(elapsed), submit=str(j["submit"]),
                          start=str(j["start"]) if begun else "Unknown", end="Unknown" if open_ else str(j["end"]),
                          comment=j["comment"], name=j["name"], **kw)

    def __call__(self, argv, env, timeout, max_bytes):
        t = lambda flag: calendar.timegm(time.strptime(argv[argv.index(flag) + 1], "%Y-%m-%dT%H:%M:%S"))
        call = {"ids": argv[argv.index("-j") + 1].split(",")} if "-j" in argv else {"S": t("-S"), "E": t("-E")}
        self.calls.append(call)
        if self.hook:
            self.hook(call)
        if self.fail:
            raise self.fail
        if "ids" in call:
            jobs = [j for j in self.jobs.values() if j["jobid"] in call["ids"]]
        else:                       # without -D: the newest record of each ID among those that overlap the window
            jobs = {j["jobid"]: j for j in [*self.earlier, *self.jobs.values()]
                    if j["since"] <= call["E"] and (j["end"] is None or j["end"] >= call["S"])}.values()
        return "".join(self.line(j) + "\n" for j in jobs) + self.extra


class CacheTestBase(unittest.TestCase):
    def setUp(self):
        jw.clear_caches()
        self.addCleanup(jw.clear_caches)
        self.c = Cluster()
        for target, name, new in ((jw, "run_capped", self.c), (jw.time, "time", lambda: self.c.now)):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    def url(self, days=7, extra="", to=None, frm=None):
        to = self.c.now if to is None else to
        frm = to - days * DAY if frm is None else frm
        return f"/api/jobstats/jobs?from={int(frm * 1000)}&to={int(to * 1000)}{extra}"

    def raw(self, *a, headers=None, **kw):
        return dashboard_app.app.test_client().get(self.url(*a, **kw), headers=headers)

    def get(self, *a, **kw):
        r = self.raw(*a, **kw)
        self.assertEqual(r.status_code, 200, r.data[:200])
        return r.get_json()

    def ids(self, body):
        return [j["jobid"] for j in body["jobs"]]

    def job(self, body, jobid):
        return next(j for j in body["jobs"] if j["jobid"] == str(jobid))


class DeltaTests(CacheTestBase):
    def test_second_request_is_a_small_query(self):
        self.c.add(1, T0 - 5000, T0 - 4000, comment=OK)
        first = self.get()
        self.assertEqual((first["refresh"], first["stale"], first["sacct_at"]), ("load", False, T0 * 1000))
        self.assertEqual(len(self.c.calls), 1)
        self.assertLessEqual(self.c.calls[0]["S"], T0 - 7 * DAY)
        self.assertGreaterEqual(self.c.calls[0]["E"], T0)

        self.c.now = T0 + 60
        second = self.get()
        self.assertEqual(second["refresh"], "delta")
        self.assertEqual(second["sacct_at"], (T0 + 60) * 1000)
        self.assertEqual([c["S"] for c in self.c.calls[1:]], [T0 - jw.DELTA_MARGIN_S])

        self.c.now += jw.DELTA_TTL_S - 1
        third = self.get()
        self.assertEqual((third["refresh"], third["stale"], third["sacct_at"]), ("none", False, (T0 + 60) * 1000))
        self.assertEqual(len(self.c.calls), 2)
        self.assertEqual(self.ids(first), self.ids(third))

    def test_delta_merges_every_kind_of_change(self):
        self.c.add(1, T0 - 5000, None)                                       # will finish
        self.c.add(2, T0 - 900, T0 - 300)                                    # summary comes on time
        self.c.add(3, T0 - 4000, T0 - 3500, submit=T0 - 5000, comment=OK)    # will be requeued
        self.c.add(4, T0 - 4000, None)                                       # record disappears
        self.c.add(5, None, None)                                            # pending, will start
        first = self.get()
        self.assertIsNone(self.job(first, 1)["end"])
        self.c.now = T0 + 300
        self.c.add(1, T0 - 5000, T0 + 100, comment=OK)
        self.c.jobs["2"]["comment"] = OK
        self.c.add(3, None, None, submit=T0 + 50)
        del self.c.jobs["4"]
        self.c.add(5, T0 + 60, None, submit=T0 - 10)
        self.c.add(6, T0 + 200, None)
        body = self.get()
        self.assertEqual(sorted(self.ids(body)), ["1", "2", "3", "5", "6"])
        self.assertEqual((self.job(body, 1)["state"], self.job(body, 1)["end"], self.job(body, 1)["summary_state"]),
                         ("COMPLETED", T0 + 100, "ok"))
        self.assertEqual(self.job(body, 2)["summary_state"], "ok")
        self.assertEqual(self.job(body, 3)["key"], f"3@{T0 + 50}")
        self.assertEqual(self.job(body, 5)["elapsed_s"], 240)

    def test_job_whose_end_arrives_late_is_not_lost(self):
        """slurmdbd replays an end time older than the delta reaches: the open row must not just vanish."""
        self.c.add(1, T0 - 9000, None)
        self.c.add(2, T0 - 9000, None)
        self.get()
        self.c.now = T0 + 60
        self.c.add(1, T0 - 9000, T0 - 5000, comment=OK)
        del self.c.jobs["2"]
        body = self.get()
        self.assertEqual(self.ids(body), ["1"])
        self.assertEqual(self.job(body, 1)["end"], T0 - 5000)
        self.assertEqual(sorted(self.c.calls[-1]["ids"]), ["1", "2"])

    def test_failed_lookup_of_a_vanished_job_is_tried_again(self):
        self.c.add(1, T0 - 9000, None)
        self.get()
        self.c.jobs["1"]["end"] = T0 - 5000

        def fail_ids(call):
            if "ids" in call:
                raise jw.SourceError("busy", busy=True)
        self.c.hook, self.c.now = fail_ids, T0 + 60
        body = self.get()
        self.assertTrue(body["stale"])
        self.assertEqual(self.ids(body), ["1"])
        self.c.hook, self.c.now = None, T0 + 120
        body = self.get()
        self.assertFalse(body["stale"])
        self.assertEqual(self.job(body, 1)["end"], T0 - 5000)

    def test_sweep_picks_up_late_summaries(self):
        self.c.add(1, T0 - 25 * 3600, T0 - 23 * 3600)
        self.c.add(2, T0 - 42 * 3600, T0 - 40 * 3600)
        self.get()
        self.c.jobs["1"]["comment"] = self.c.jobs["2"]["comment"] = OK
        self.c.now = T0 + 60
        self.assertEqual(self.job(self.get(), 1)["summary_state"], "missing")
        self.c.now = T0 + jw.SWEEP_EVERY_S
        body = self.get()
        self.assertEqual(body["refresh"], "sweep")
        self.assertEqual(self.job(body, 1)["summary_state"], "ok")
        self.assertEqual(self.job(body, 2)["summary_state"], "missing")      # over SWEEP_MAX_S: left as loaded
        self.assertGreater(self.c.calls[-1]["S"], T0 - 24 * 3600)

    def test_fresh_sweeps_at_once(self):
        self.c.add(1, T0 - 25 * 3600, T0 - 23 * 3600)
        self.get()
        self.c.jobs["1"]["comment"] = OK
        self.c.now = T0 + 1
        body = self.get(extra="&fresh=1")
        self.assertEqual((body["refresh"], self.job(body, 1)["summary_state"]), ("sweep", "ok"))
        self.assertEqual(self.get(extra="&fresh=yes")["refresh"], "none")

    def test_clear_caches_empties_the_store(self):
        self.get()
        jw.clear_caches()
        self.assertEqual(self.get()["refresh"], "load")

    def test_store_older_than_a_chunk_is_loaded_again(self):
        self.get()
        self.c.now = T0 + jw.CHUNK_S + 1
        self.assertEqual(self.get()["refresh"], "load")


class ExtendTests(CacheTestBase):
    def fill(self, days):
        for i in range(days):
            self.c.add(100 + i, T0 - i * DAY - 7200, T0 - i * DAY - 3600, comment=OK)

    def test_only_the_missing_part_is_loaded_in_chunks(self):
        self.fill(29)
        self.c.add(1, T0 - 25 * DAY, T0 - 1 * DAY)          # overlaps every chunk
        self.get(7)
        self.c.calls.clear()
        body = self.get(30)
        self.assertEqual(body["refresh"], "load")
        self.assertEqual(len(self.c.calls), 3)
        for a, b in zip(self.c.calls, self.c.calls[1:]):
            self.assertEqual(a["S"], b["E"])                # newest first, no gap
        self.assertLess(self.c.calls[0]["E"], T0 - 6 * DAY)
        self.assertLessEqual(self.c.calls[-1]["S"], T0 - 30 * DAY)
        self.assertTrue(all(c["E"] - c["S"] <= jw.CHUNK_S + 3600 for c in self.c.calls))
        self.assertEqual(len(self.ids(body)), 30)
        self.assertEqual(len(set(self.ids(body))), 30)

    def test_cold_30_days_takes_three_calls(self):
        self.get(30)
        self.assertEqual(len(self.c.calls), 3)

    def test_failed_chunk_keeps_the_rest_and_the_retry_resumes(self):
        self.fill(29)

        def fail_third(call):
            if len(self.c.calls) == 3:
                raise jw.SourceError("sacct timed out")
        self.c.hook = fail_third
        r = self.raw(30)
        self.assertEqual((r.status_code, r.get_json()["error"]), (503, "sacct timed out"))
        failed = self.c.calls[2]
        self.assertEqual(self.get(7)["refresh"], "none")    # the kept chunks cover 7 days
        body = self.get(30)
        self.assertEqual(len(self.c.calls), 4)
        self.assertEqual(self.c.calls[3], failed)
        self.assertEqual(len(body["jobs"]), 29)

    def test_store_bytes_limit(self):
        self.fill(29)
        self.get(7)
        with patch.object(jw, "STORE_BYTES", jw._store.bytes + 100):
            r = self.raw(30)
            self.assertEqual((r.status_code, r.get_json()["error"]), (503, "too_large"))
            self.assertEqual(len(self.get(7)["jobs"]), 7)

    def test_store_bytes_limit_does_not_stop_a_delta(self):
        self.fill(5)
        self.get(7)
        self.c.now = T0 + 60
        self.c.add(1, T0, None)
        with patch.object(jw, "STORE_BYTES", jw._store.bytes):
            body = self.get(7)
        self.assertEqual((body["refresh"], len(body["jobs"])), ("delta", 6))

    def test_store_bytes_matches_its_entries(self):
        self.fill(29)
        self.get(30)
        self.c.now = T0 + 600
        self.c.add(5, T0, None, name="x" * 200)
        self.get(30)
        self.assertEqual(jw._store.bytes, sum(jw._entry_bytes(e) for e in jw._store.rows.values()))

    def test_store_slides_and_falls_back_after_a_wide_look(self):
        self.fill(85)
        self.get(90)
        self.assertEqual(len(jw._store.rows), 85)
        self.c.now = T0 + 3600
        self.get(7)
        self.assertEqual(len(jw._store.rows), 85)
        self.c.now = T0 + jw.WIDE_IDLE_S + 60
        self.get(7)
        self.assertGreaterEqual(jw._store.from_s, self.c.now - 32 * DAY)
        self.assertLess(len(jw._store.rows), 33)
        self.assertEqual(self.get(30)["refresh"], "none")   # 30 days are still held
        self.assertEqual(jw._store.bytes, sum(jw._entry_bytes(e) for e in jw._store.rows.values()))

    def test_page_30_day_range_is_not_a_wide_look(self):
        self.get(30)
        self.c.now = T0 + 20 * DAY // 48
        for _ in range(3):
            self.c.now += jw.WIDE_IDLE_S
            self.assertIn(self.get(30)["refresh"], ("delta", "sweep"))


class RequeueTests(CacheTestBase):
    """sacct shows the newest record that overlaps the queried window, so an old chunk returns a job's old run."""

    def state(self, body, jobid):
        j = self.job(body, jobid)
        return j["state"], j["submit"], j["end"]

    def test_older_chunk_does_not_replace_the_current_run(self):
        self.c.add(1, T0 - 12 * DAY, None)                                      # requeued, finished
        self.c.requeue(1, T0 - 3 * DAY, start=T0 - 3 * DAY + 60, end=T0 - 2 * DAY, comment=OK)
        self.c.add(2, T0 - 12 * DAY, None)                                      # requeued, running
        self.c.requeue(2, T0 - 3 * DAY, start=T0 - 3 * DAY + 60)
        self.c.add(3, T0 - 12 * DAY, None)                                      # requeued twice, pending
        self.c.requeue(3, T0 - 11 * DAY, start=T0 - 11 * DAY)
        self.c.requeue(3, T0 - 3 * DAY)
        self.c.add(4, T0 - 25 * DAY, None)                                      # both runs ended before the 7 days
        self.c.requeue(4, T0 - 15 * DAY, start=T0 - 15 * DAY, end=T0 - 9 * DAY, comment=OK)
        want = {1: ("COMPLETED", T0 - 3 * DAY, T0 - 2 * DAY), 2: ("RUNNING", T0 - 3 * DAY, None),
                3: ("PENDING", T0 - 3 * DAY, None), 4: ("COMPLETED", T0 - 15 * DAY, T0 - 9 * DAY)}
        self.get(7)
        for days, extra in ((30, ""), (30, "&fresh=1"), (90, "")):
            body = self.get(days, extra)
            self.assertEqual({i: self.state(body, i) for i in want}, want, (days, extra))
        self.assertEqual(jw._store.bytes, sum(jw._entry_bytes(e) for e in jw._store.rows.values()))
        jw.clear_caches()                                                       # and in one cold load of 9 chunks
        body = self.get(90)
        self.assertEqual({i: self.state(body, i) for i in want}, want)

    def test_older_chunk_with_the_same_submit_time(self):
        """Submitted and requeued within one second: the submit time does not tell the two records apart."""
        self.c.add(1, T0 - 20 * DAY, None, submit=T0 - 21 * DAY)
        self.c.requeue(1, T0 - 6 * DAY, submit=T0 - 21 * DAY, start=T0 - 5 * DAY, end=T0 - 4 * DAY, comment=OK)
        want = ("COMPLETED", T0 - 21 * DAY, T0 - 4 * DAY)
        self.get(5)
        self.assertEqual(self.state(self.get(30), 1), want)

    def test_delta_follows_a_requeue(self):
        """Right after a requeue sacct may still show only the ended run; the next record follows."""
        self.c.add(1, T0 - 5000, None)
        self.get()
        self.c.now = T0 + 60
        self.c.jobs["1"].update(end=T0 + 30, state="REQUEUED")
        self.assertEqual(self.state(self.get(), 1), ("REQUEUED", T0 - 5010, T0 + 30))
        self.c.now = T0 + 200
        self.c.earlier.append(self.c.jobs["1"])
        self.c.add(1, None, None, submit=T0 + 30)
        self.assertEqual(self.state(self.get(), 1), ("PENDING", T0 + 30, None))
        self.c.now = T0 + 300
        self.c.add(1, T0 + 250, None, submit=T0 + 30)
        self.assertEqual(self.state(self.get(), 1), ("RUNNING", T0 + 30, None))

    def test_delta_requeue_with_the_same_submit_time(self):
        self.c.add(1, T0 - 5, None, submit=T0 - 5)
        self.get()
        self.c.now = T0 + 60
        self.c.requeue(1, T0 - 5, submit=T0 - 5)
        self.assertEqual(self.state(self.get(), 1), ("PENDING", T0 - 5, None))

    def test_delta_that_returns_only_the_old_run_keeps_a_finished_new_one(self):
        """An old record that slurmdbd never closed overlaps every window."""
        self.c.add(1, T0 - 9 * 3600, None)
        self.c.requeue(1, None, since=T0 - 8 * 3600, submit=T0 - 8 * 3600, start=T0 - 8 * 3600, end=T0 - 7 * 3600, comment=OK)
        want = ("COMPLETED", T0 - 8 * 3600, T0 - 7 * 3600)
        self.assertEqual(self.state(self.get(), 1), want)
        self.c.now = T0 + 60
        body = self.get()
        self.assertEqual((body["refresh"], self.state(body, 1)), ("delta", want))

    def test_delta_that_returns_only_the_old_run_looks_up_an_open_new_one(self):
        self.c.add(1, T0 - 9000, None)
        self.c.requeue(1, T0 - 600, submit=T0 - 600)
        self.assertEqual(self.state(self.get(), 1), ("PENDING", T0 - 600, None))
        self.c.now = T0 + 60
        self.c.jobs["1"]["since"] = T0 + 9000                                   # held: the delta shows the old run
        body = self.get()
        self.assertEqual(self.c.calls[-1], {"ids": ["1"]})
        self.assertEqual(self.state(body, 1), ("PENDING", T0 - 600, None))


class TrimTests(CacheTestBase):
    def test_memory_goes_back_after_a_large_drop_only(self):
        for i in range(60):
            self.c.add(100 + i, T0 - i * DAY - 7200, T0 - i * DAY - 3600, comment=OK)
        free = []

        def trim(pad):
            free.append(jw._cache_lock.acquire(blocking=False))
            jw._cache_lock.release()
        with patch.object(jw, "_malloc_trim", trim), patch.object(jw, "TRIM_ROWS", 20):
            self.get(90)
            self.get(7)
            self.c.now += DAY                       # one day of rows leaves, then 29 days of them
            self.get(90)
            self.assertEqual(free, [])
            self.c.now += jw.WIDE_IDLE_S + 60
            self.get(7)
            self.assertEqual(free, [True])
            self.c.now += 60
            self.get(7)
            self.assertEqual(len(free), 1)


class SameAnswerTests(CacheTestBase):
    def test_store_and_direct_give_the_same_answer(self):
        for i in range(1, 9):
            self.c.add(i, T0 - i * 7000, T0 - i * 6000, comment=[OK, "JS1:Short", "JS1:None", MISSING, "note"][i % 5],
                       gpu=i % 3 > 0, name=f"r\u00e9s{i} \u2713")
        self.c.add(20, T0 - 500, None)
        self.c.add(21, None, None)
        self.c.add(22, None, T0 - 100, state="CANCELLED by 1001")
        self.c.add(23, T0 - 9 * DAY, T0 - 8 * DAY)          # before the window
        self.c.extra = "garbage\n"
        for extra in ("", "&gpus=1"):
            for cap in (60000, 4):
                with patch.object(jw, "MAX_ROWS", cap):
                    jw.clear_caches()
                    stored = self.raw(extra=extra).data
                    with patch.object(jw, "LIVE_SLACK_S", -1):
                        jw.clear_caches()
                        direct = self.raw(extra=extra).data
                a, b = json.loads(stored), json.loads(direct)
                self.assertEqual((a.pop("refresh"), b.pop("refresh")), ("load", "direct"))
                self.assertEqual(a, b)
                self.assertEqual(list(a), list(b))
                self.assertGreater(len(a["jobs"]), 3)

    def test_rows_are_build_row_output(self):
        self.c.add(1, T0 - 500, T0 - 100, comment=OK, name="r\u00e9s")
        rec = jw.parse_sacct(self.c.line(self.c.jobs["1"]))[0][0]
        want = json.dumps(jw.build_row(rec, T0)[0], separators=(",", ":")).encode()
        self.assertIn(b'{"jobs":[' + want + b"],", self.raw().data)

    def test_unparsed_lines_are_not_counted_twice(self):
        self.c.add(1, T0 - 500, None, name="two\nlines")
        self.assertEqual(self.get()["counts"]["unparsed"], 2)
        self.c.now += 60
        self.assertEqual(self.get()["counts"]["unparsed"], 2)
        self.assertEqual(self.get(30)["counts"]["unparsed"], 2)

    def test_gzip(self):
        for i in range(200):
            self.c.add(i + 1, T0 - 500, T0 - 100, name="x" * 200)
        plain = self.raw()
        packed = self.raw(headers={"Accept-Encoding": "gzip"})
        self.assertIsNone(plain.headers.get("Content-Encoding"))
        self.assertEqual(packed.headers["Content-Encoding"], "gzip")
        self.assertEqual(packed.headers["Vary"], "Accept-Encoding")
        self.assertEqual(json.loads(gzip.decompress(packed.data))["jobs"], plain.get_json()["jobs"])


class RoutingTests(CacheTestBase):
    def test_past_window_inside_the_store(self):
        self.c.add(1, T0 - 3 * DAY, T0 - 3 * DAY + 60)
        self.c.add(2, T0 - 100, None)
        self.get(7)
        body = self.get(frm=T0 - 4 * DAY, to=T0 - 2 * DAY)
        self.assertEqual((body["refresh"], self.ids(body)), ("none", ["1"]))
        self.assertEqual(len(self.c.calls), 1)

    def test_past_window_is_refreshed_when_the_store_is_old(self):
        """The window may end after the last refresh, so it follows the same rules as a live one."""
        self.get(7)
        self.c.now = T0 + 3 * 3600
        self.c.add(1, T0 + 60, T0 + 120)
        self.assertEqual(self.ids(self.get(frm=T0, to=T0 + 3600)), ["1"])

    def test_past_window_outside_the_store_goes_direct(self):
        self.c.add(1, T0 - 20 * DAY, T0 - 20 * DAY + 60)
        self.get(7)
        body = self.get(frm=T0 - 21 * DAY, to=T0 - 19 * DAY)
        self.assertEqual((body["refresh"], self.ids(body), body["sacct_at"]), ("direct", ["1"], T0 * 1000))
        self.assertEqual(self.c.calls[-1], {"S": T0 // 60 * 60 - 21 * DAY, "E": -(-T0 // 60) * 60 - 19 * DAY})
        self.c.now += 5
        again = self.get(frm=T0 - 21 * DAY, to=T0 - 19 * DAY)
        self.assertEqual((len(self.c.calls), again["sacct_at"]), (2, T0 * 1000))
        self.get(frm=T0 - 21 * DAY, to=T0 - 19 * DAY, extra="&fresh=1")
        self.assertEqual(len(self.c.calls), 3)

    def test_slightly_old_clock_makes_no_extra_query(self):
        self.get(7)
        self.get(7, to=T0 - 200)
        self.assertEqual(len(self.c.calls), 1)


class BusyTests(CacheTestBase):
    def hold_slot(self):
        self.assertTrue(jw._sacct_slot.acquire(blocking=False))
        self.addCleanup(jw._sacct_slot.release)

    def test_warm_store_answers_when_sacct_is_busy(self):
        self.c.add(1, T0 - 500, T0 - 100)
        self.get()
        self.hold_slot()
        self.c.now = T0 + 120
        body = self.get()
        self.assertEqual((body["stale"], body["sacct_at"], self.ids(body), body["refresh"]),
                         (True, T0 * 1000, ["1"], "none"))
        self.c.now = T0 + jw.STALE_MAX_S + 1
        r = self.raw()
        self.assertEqual((r.status_code, r.headers["Retry-After"]), (503, "2"))

    def test_cold_store_answers_503_at_once_when_sacct_is_busy(self):
        self.hold_slot()
        r = self.raw()
        self.assertEqual((r.status_code, r.headers["Retry-After"]), (503, "2"))
        self.assertEqual(self.c.calls, [])

    def test_failed_delta_changes_nothing(self):
        self.c.add(1, T0 - 500, None)
        self.get()
        self.c.now, self.c.fail = T0 + 60, jw.SourceError("sacct timed out")
        self.assertTrue(self.get()["stale"])
        self.c.fail = None
        self.c.now = T0 + 90
        self.assertEqual(self.get()["stale"], False)
        self.assertEqual(self.c.calls[-1]["S"], T0 - jw.DELTA_MARGIN_S)

    def test_cold_store_single_flight(self):
        """Two tabs on a cold service: one load, two answers. A third request is told to retry."""
        self.c.add(1, T0 - 500, T0 - 100)
        started, go = threading.Event(), threading.Event()

        def hook(call):
            started.set()
            go.wait(10)
        self.c.hook = hook
        out = []
        threads = [threading.Thread(target=lambda: out.append(self.raw())) for _ in range(2)]
        threads[0].start()
        try:
            self.assertTrue(started.wait(5))
            threads[1].start()
            deadline = time.monotonic() + 5
            while not jw._load_waiter.locked() and time.monotonic() < deadline:
                time.sleep(0.01)
            third = self.raw()
        finally:
            go.set()
            for t in threads:
                t.join(10)
        self.assertEqual((third.status_code, third.headers["Retry-After"]), (503, "2"))
        self.assertEqual([r.status_code for r in out], [200, 200])
        self.assertEqual([self.ids(r.get_json()) for r in out], [["1"], ["1"]])
        self.assertEqual(len(self.c.calls), 1)

    def test_covered_window_does_not_wait_for_a_long_load(self):
        self.c.add(1, T0 - 500, T0 - 100)
        self.get(7)
        started, go = threading.Event(), threading.Event()

        def hook(call):
            started.set()
            go.wait(10)
        self.c.hook = hook
        t = threading.Thread(target=lambda: self.raw(90))
        t.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertFalse(self.get(7)["stale"])
            self.c.now = T0 + 60
            with patch.object(jw, "WARM_WAIT_S", 0.1):
                body = self.get(7)
            self.assertEqual((body["stale"], self.ids(body)), (True, ["1"]))
        finally:
            go.set()
            t.join(10)

    def test_store_emptied_while_a_request_waits(self):
        """The rows a waiting request counted on are gone: it waits for the load like any cold request."""
        self.c.add(1, T0 - 500, T0 - 100)
        self.get()
        self.c.now = T0 + 60
        real, tries = threading.Lock(), []
        real.acquire()

        class Lock:
            def acquire(self, blocking=True, timeout=-1):
                tries.append(timeout)
                if timeout == jw.WARM_WAIT_S:
                    jw._store.clear()
                    return False
                if timeout == -1:
                    return False
                real.release()
                return real.acquire(timeout=1)

            def release(self):
                real.release()
        with patch.object(jw, "_refresh_lock", Lock()):
            body = self.get()
        self.assertEqual((body["refresh"], self.ids(body)), ("load", ["1"]))
        self.assertEqual(tries, [-1, jw.WARM_WAIT_S, 0.25])
        self.assertFalse(real.locked() or jw._load_waiter.locked())

    def test_refresh_lock_is_free_after_an_error(self):
        self.c.fail = RuntimeError("boom")
        with self.assertLogs("jobstats_web", "ERROR"):
            self.assertEqual(self.raw().status_code, 500)
        self.c.fail = None
        self.assertEqual(self.get()["refresh"], "load")


@unittest.skipUnless(js.NODE, "node not installed")
class PageLoadTests(unittest.TestCase):
    """load() and reload() of the real page under Node."""

    def test_only_the_reload_button_asks_for_fresh_data(self):
        urls, _ = js.run_page(
            "await respond(payload(false)); click('#js-range', '30d'); await respond(payload(false));"
            "$('#js-reload').listeners.click.forEach((f) => f({}));"
            "global.setTimeout = (f) => f(); await respond({ error: 'busy' }, 503);"
            "await respond(payload(false)); click('#js-range', '7d'); return fetches.map((f) => f.url);")
        self.assertEqual([u.endswith("&fresh=1") for u in urls], [False, False, True, True, False], urls)

    def test_label_shows_the_time_and_age_of_the_data(self):
        out, _ = js.run_page(
            "const r = [], at = (x) => { const u = $('#js-updated'); r.push([text(u), u.className]); };"
            "const t = (ms) => new Date(ms).toLocaleTimeString('en-GB', { hour12: false });"
            "const again = async (x) => { $('#js-reload').listeners.click.forEach((f) => f({}));"
            " await respond(payload(false, x)); at(); };"
            "await respond(payload(false)); at(); const now = payload(false).generated_at;"
            "await again({ sacct_at: now - 5000, stale: false });"
            "await again({ sacct_at: now - 7 * 60000 - 5000, stale: true });"
            "await again({ sacct_at: now - 30000, stale: true });"
            "return [r, t(now), t(now - 5000), t(now - 7 * 60000 - 5000), t(now - 30000)];")
        seen, now, t5, t7, t30 = out
        self.assertEqual([s[0] for s in seen], [
            "sacct at " + now, "sacct at " + t5, "sacct at " + t7 + " (7 min old, could not refresh)",
            "sacct at " + t30 + " (under 1 min old, could not refresh)"])
        self.assertEqual(["bad" in s[1].split() for s in seen], [False, False, True, True])
        self.assertTrue(all("last-updated" in s[1].split() for s in seen))

    BUSY = ("let now = Date.now(), waits = [], next = null; Date.now = () => now;"
            "global.setTimeout = (f, ms) => { waits.push(ms); next = () => { now += ms; f(); }; };"
            "const say = async (error, after) => { fetches[fetches.length - 1].resolve({ status: 503, ok: false,"
            " statusText: 'x', headers: { get: () => after }, json: async () => ({ error }) }); await flush(); await flush(); };"
            "const msg = () => text($('#js-msg'));")

    def test_busy_answers_are_retried_for_longer_than_a_cold_90_day_load(self):
        out, _ = js.run_page(self.BUSY +
            "const r = []; let n = 0; const t0 = now;"
            "while (next !== null || n === 0) { next = null; await say('busy', '2'); n++; r.push(msg());"
            " if (next) { next(); if (n < 3) r.push(msg()); } if (n > 200) break; }"
            "return [r.slice(0, 5), r[r.length - 1], n, now - t0, fetches.length];")
        first, last, n, waited, sent = out
        busy = "Another request is using sacct. Waiting for it"
        self.assertEqual(first, [f"{busy}…", f"{busy}…", f"{busy} (2 s so far)…", f"{busy} (2 s so far)…",
                                 f"{busy} (4 s so far)…"])
        self.assertEqual(last, "sacct is still busy after 90 s. Press Reload to try again.")
        self.assertEqual((n, waited, sent), (46, 90000, 46))

    def test_a_failing_sacct_is_retried_three_times_only(self):
        out, _ = js.run_page(self.BUSY +
            "const r = []; await say('busy', '2'); next();"
            "for (let i = 0; i < 4; i++) { next = null; await say('sacct timed out', null); r.push(msg()); if (next) next(); }"
            "return [r, fetches.length, next === null];")
        retry = "sacct did not answer (sacct timed out), retrying in 2 s…"
        self.assertEqual(out, [[retry] * 3 + ["Request failed (503): sacct timed out"], 5, True])

    def test_a_new_range_starts_its_own_wait(self):
        out, _ = js.run_page(self.BUSY +
            "await say('busy', '2'); now += 80000; const old = next; click('#js-range', '30d'); const n = fetches.length;"
            "old(); const same = fetches.length === n; now += 20000; next = null; await say('busy', '2');"
            "return [same, next !== null, msg()];")
        self.assertEqual(out[:2], [True, True])

    def test_long_range_says_the_first_load_is_slow(self):
        out, _ = js.run_page(
            "const r = [text($('#js-msg'))]; await respond(payload(false));"
            "click('#js-range', '90d'); r.push(text($('#js-msg'))); await respond(payload(false));"
            "click('#js-range', '30d'); r.push(text($('#js-msg'))); return r;")
        slow = "The first load of a long range can take half a minute."
        self.assertEqual([slow in m for m in out], [False, True, False], out)


if __name__ == "__main__":
    unittest.main()
