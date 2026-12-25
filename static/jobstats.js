/* Jobstats explorer (Jobs, Groups and Scatter), job details and comparison.
   Logic without DOM access lives in jobstats-core.js. Job text (names, states, nodes) only
   reaches the page through textContent or attribute setters, never through innerHTML. */
(function () {
  "use strict";
  const C = window.JobstatsCore;
  const DASH = C.DASH;
  const $ = (s) => document.querySelector(s);
  const DAY_MS = 86400000;
  const RANGES = { "1d": 1, "7d": 7, "30d": 30, "90d": 90 };
  const PAGE = 300;
  const GPAGE = 100;
  const MEMBER_LIMIT = 200;

  const DEF = { range: "7d", from: null, to: null, q: "", gpus: "all", mingh: 0, metric: "gpu_pct", below: null, above: null,
                sort: "end", dir: "desc", view: "jobs", by: "family", per: false, gsort: "gpu_hours", gdir: "desc",
                size: "gpuh", split: "0", x: "gpu_pct", y: "sm" };
  const AXIS_KEYS = C.SCATTER_AXES.map((a) => a.key);
  const st = Object.assign({}, DEF, { limit: PAGE, glimit: GPAGE, data: null, open: new Set(), cache: null });

  // ------------------------------------------------------------------ DOM helpers

  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v == null || v === false) continue;
        if (k === "class") e.className = v;
        else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
        else e.setAttribute(k, v === true ? "" : v);
      }
    }
    for (const k of kids) if (k != null) e.append(k instanceof Node ? k : String(k));
    return e;
  }

  function svgEl(tag, attrs) {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
    return e;
  }

  function duty(v) {
    return barCell(v, v < C.LOW_DUTY_PCT ? "var(--low)" : "var(--duty)");
  }

  function dutyTitle(r) {
    if (r.gpu_pct != null) return null;
    if (r.summary_state !== "ok") return C.summaryLabel(r, st.nowS).title;
    return r.alloc_gpus ? "No GPU reported duty" : "No GPUs allocated";
  }

  function pill(row) {
    const s = C.summaryLabel(row, st.nowS);
    return el("span", { class: "js-pill " + s.cls, title: s.title }, s.text);
  }

  function stateCell(state) {
    const base = state.split(" ")[0];
    return el("span", { class: "st-" + base.replace(/[^A-Z_]/g, ""), title: state }, base);
  }

  // Reuse both formatters across rows and searches.
  const shortTime = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", hour: "2-digit",
                                                        minute: "2-digit", hour12: false });
  const longTime = new Intl.DateTimeFormat("en-GB", { year: "numeric", day: "2-digit", month: "short",
                                                       hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  const fmtTime = (s) => s == null ? DASH : shortTime.format(s * 1000);
  const fmtDateTime = (s) => s == null ? DASH : longTime.format(s * 1000);

  function endText(r) {
    if (r.not_started) return "never started";
    if (r.end == null) return "running";
    return fmtTime(r.end);
  }

  function jobHref(r) {
    return "jobstats?job=" + encodeURIComponent(r.jobid) + "&submit=" + encodeURIComponent(r.submit);
  }

  function jobLink(r) {
    return el("a", { href: jobHref(r), "data-job": r.jobid }, r.jobid);
  }

  const memCell = (r) => (r.gpu_mem_peak_b == null ? DASH : C.fmtGB(r.gpu_mem_peak_b) + " · " + C.fmtPct(r.gpu_mem_peak_pct, 0));
  const peak = (p) => (p ? "max " + C.fmtPct(p.max, 0) : DASH);
  const peak2 = (p) => (p ? "med " + C.fmtPct(p.median, 0) + " · max " + C.fmtPct(p.max, 0) : DASH);
  const share = (v) => (v == null ? DASH : C.fmtPct(v * 100, 0));
  const MEAN_TITLE = "GPU-time weighted mean over jobs with a summary";

  // ------------------------------------------------------------------ ticked jobs (Compare)

  // Kept outside DEF: Reset and range changes must not untick jobs.
  let picks = [];

  function pickState(r) {
    const checked = picks.some((p) => p.key === r.key);
    const why = C.compareBlock(r) ||
      (!checked && picks.length >= C.COMPARE_MAX ? "Compare takes up to " + C.COMPARE_MAX + " jobs" : null);
    return { checked, why };
  }

  function pickBox(r) {
    const s = pickState(r);
    const box = el("input", { type: "checkbox", "data-pick": r.key, "aria-label": "Compare job " + r.jobid,
                              title: s.why || "Add to Compare", disabled: !!s.why });
    box.checked = s.checked;
    return el("label", null, box);
  }

  let rowIndex = { data: null, map: new Map() };
  function rowByKey(key) {
    if (rowIndex.data !== st.data) rowIndex = { data: st.data, map: new Map(st.data.jobs.map((r) => [r.key, r])) };
    return rowIndex.map.get(key);
  }

  function setPicks(next) {
    picks = next;
    $("#js-cmpbar").hidden = !picks.length;
    $("#js-cmp-go").disabled = picks.length < 2;
    $("#js-picked").textContent = picks.length + " picked";
    $("#js-cmp-go").title = picks.length < 2 ? "Tick another job to compare" : "Compare SM activity";
    $("#js-cmp-chips").replaceChildren(...picks.map((p) => {
      const chip = el("button", { type: "button", class: "js-chip js-cmp-chip", title: p.name + "\nClick to remove" },
        p.jobid + " " + p.name + " ×");
      chip.addEventListener("click", () => setPicks(picks.filter((x) => x.key !== p.key)));
      return chip;
    }));
    // Update the boxes in place, so ticking keeps the keyboard focus and the scroll position.
    document.querySelectorAll("input[data-pick]").forEach((box) => {
      const r = rowByKey(box.dataset.pick);
      if (!r) return;
      const s = pickState(r);
      box.checked = s.checked;
      box.disabled = !!s.why;
      box.title = s.why || "Add to Compare";
    });
  }

  // ------------------------------------------------------------------ columns

  const COLS = [
    { k: "pick", def: true, fixed: true, h: "", nosort: true, cls: "js-pick", cell: pickBox },
    { k: "jobid", def: true, fixed: true, h: "Job ID", cell: jobLink, tot: () => "Visible" },
    { k: "name", def: true, h: "Name", cls: "name", cell: (r) => r.name, title: (r) => r.name,
      tot: (a, rows) => C.fmtNum(a.jobs) + " jobs" +
        (rows.length > a.jobs ? " (+" + C.fmtNum(rows.length - a.jobs) + " never started, not counted)" : "") },
    { k: "user", def: true, h: "User", cell: (r) => r.user || DASH },
    { k: "state", def: true, h: "State", cell: (r) => stateCell(r.state) },
    { k: "end", def: true, h: "End", cell: endText,
      title: (r) => "submit " + fmtDateTime(r.submit) + "\nstart " + fmtDateTime(r.start) + "\nend " + fmtDateTime(r.end) },
    { k: "elapsed_s", def: true, h: "Elapsed", n: 1, cell: (r) => C.fmtElapsed(r.elapsed_s) },
    { k: "alloc_gpus", def: true, h: "GPUs", n: 1, cell: (r) => String(r.alloc_gpus) },
    { k: "gpu_hours", def: true, h: "GPU-h", n: 1, cell: (r) => (r.alloc_gpus ? C.fmtGpuHours(r.gpu_hours) : DASH),
      tot: (a) => C.fmtGpuHours(a.gpu_hours) },
    { k: "nodes", h: "Node", cls: "nodes", cell: (r) => r.nodes.join(",") || DASH, title: (r) => r.nodes.join(",") },
    { k: "gpu_pct", def: true, h: "GPU %", n: 1, cell: (r) => duty(r.gpu_pct), title: dutyTitle, tot: (a) => duty(a.gpu_pct.mean), ttl: MEAN_TITLE },
    { k: "sm", def: true, h: "SM", n: 1, cell: (r) => C.fmtPct(r.sm), tot: (a) => C.fmtPct(a.sm.mean), ttl: MEAN_TITLE },
    { k: "tc", h: "TC", n: 1, cell: (r) => C.fmtPct(r.tc), tot: (a) => C.fmtPct(a.tc.mean), ttl: MEAN_TITLE },
    { k: "dram", h: "DRAM", n: 1, cell: (r) => C.fmtPct(r.dram), tot: (a) => C.fmtPct(a.dram.mean), ttl: MEAN_TITLE },
    { k: "gpu_mem_peak_pct", h: "GPU mem peak", n: 1, cell: memCell, tot: (a) => peak(a.gpu_mem_peak_pct),
      ttl: "Largest per-job peak", htitle: "Largest peak used on any GPU (GB = 1024³ bytes) and the largest peak as % of a GPU's memory. " +
        "On mixed GPU models the two can come from different GPUs." },
    { k: "cpu_eff", h: "CPU eff", n: 1, cell: (r) => C.fmtPct(r.cpu_eff), tot: (a) => C.fmtPct(a.cpu_eff.mean),
      ttl: "CPU-seconds used / allocated, jobs with a summary" },
    { k: "cpu_mem_peak_pct", h: "CPU mem peak", n: 1, cell: (r) => C.fmtPct(r.cpu_mem_peak_pct, 0),
      tot: (a) => peak(a.cpu_mem_peak_pct), ttl: "Largest per-job peak", htitle: "Peak on the fullest node, % of allocated memory" },
    { k: "power_w", h: "Power W", n: 1, cell: (r) => C.fmtNum(r.power_w, 0), tot: (a) => C.fmtNum(a.power_w.mean, 0),
      ttl: MEAN_TITLE, htitle: "Mean power per GPU" },
    { k: "summary_state", h: "Summary", cell: pill,
      tot: (a) => "ok " + C.fmtNum(a.states.ok || 0) + " of " + C.fmtNum(a.jobs) },
  ];
  const COLKEYS = COLS.filter((c) => !c.nosort).map((c) => c.k);
  const MEMBER_COLS = COLS.filter((c) => !["gpu_mem_peak_pct", "cpu_mem_peak_pct", "power_w"].includes(c.k));

  function rowEl(r, cols) {
    const tr = el("tr", { class: r.end == null && !r.not_started ? "js-running" : null });
    for (const c of cols) {
      tr.append(el("td", { class: [c.n ? "n" : "", c.cls || ""].join(" ").trim() || null,
                           "data-label": c.h, title: c.title ? c.title(r) : null }, c.cell(r)));
    }
    return tr;
  }

  function sortHead(cols, key, dir, attr) {
    const tr = el("tr");
    for (const c of cols) {
      if (c.nosort) { tr.append(el("th", { class: c.cls || null }, c.h)); continue; }
      const on = c.k === key;
      const truncated = c.k === "share" && st.data.truncated;
      const th = el("th", { class: c.n ? "n" : null, title: truncated ? c.htitle + " (truncated response)" : c.htitle || null,
                            "aria-sort": on ? (dir === "asc" ? "ascending" : "descending") : null });
      th.append(el("button", { type: "button", class: "js-sort", [attr]: c.k },
                   c.h + (truncated ? "*" : ""), el("span", { class: "ar" }, on ? (dir === "asc" ? "▲" : "▼") : "")));
      tr.append(th);
    }
    return tr;
  }

  // ------------------------------------------------------------------ URL state

  const num = (v) => (v === null || v === "" || !Number.isFinite(Number(v)) ? null : Number(v));
  const pick = (v, ok, d) => (ok.includes(v) ? v : d);

  function readUrl() {
    const p = new URLSearchParams(location.search);
    st.range = pick(p.get("range"), [...Object.keys(RANGES), "custom"], DEF.range);
    const minute = (ms) => (ms ? Math.floor(ms / 60000) * 60000 : null);
    st.from = minute(Date.parse(p.get("from") || ""));
    st.to = minute(Date.parse(p.get("to") || ""));
    if (st.range === "custom" && !(st.from && st.to)) st.range = DEF.range;
    if (p.has("from") && p.has("to") && st.from && st.to) st.range = "custom";
    st.q = p.get("q") || "";
    st.gpus = pick(p.get("gpus"), ["all", "0", "1", "2-7", "8+"], DEF.gpus);
    st.mingh = Number(pick(p.get("mingh"), ["0", "1", "10", "100"], "0"));
    st.metric = pick(p.get("metric"), C.FILTER_METRICS.map((m) => m.key), DEF.metric);
    st.below = num(p.get("below"));
    st.above = num(p.get("above"));
    st.sort = pick(p.get("sort"), COLKEYS, DEF.sort);
    st.dir = pick(p.get("dir"), ["asc", "desc"], DEF.dir);
    st.view = pick(p.get("view"), ["jobs", "groups", "scatter"], DEF.view);
    st.size = pick(p.get("size"), ["gpuh", "equal"], DEF.size);
    st.split = pick(p.get("split"), ["0", "1"], DEF.split);
    st.x = pick(p.get("x"), AXIS_KEYS, DEF.x);
    st.y = pick(p.get("y"), AXIS_KEYS, DEF.y);
    st.per = p.get("per") === "1";
    st.by = pick(p.get("by"), ["name", "array", "family"], DEF.by);
    st.gsort = pick(p.get("gsort"), GCOLKEYS, DEF.gsort);
    st.gdir = pick(p.get("gdir"), ["asc", "desc"], DEF.gdir);
  }

  function isoMinute(ms) { return new Date(ms).toISOString().slice(0, 16) + "Z"; }

  function writeUrl() {
    const p = new URLSearchParams();
    if (st.range === "custom") { p.set("from", isoMinute(st.from)); p.set("to", isoMinute(st.to)); }
    else if (st.range !== DEF.range) p.set("range", st.range);
    if (st.q) p.set("q", st.q);
    for (const k of ["gpus", "sort", "dir", "view", "by", "gsort", "gdir", "size", "split", "x", "y"]) if (st[k] !== DEF[k]) p.set(k, st[k]);
    if (st.per) p.set("per", "1");
    if (st.mingh) p.set("mingh", st.mingh);
    if (st.metric !== DEF.metric) p.set("metric", st.metric);
    if (st.below != null) p.set("below", st.below);
    if (st.above != null) p.set("above", st.above);
    const qs = p.toString();
    history.replaceState(null, "", location.pathname + (qs ? "?" + qs : ""));
  }

  // ------------------------------------------------------------------ data

  function bounds() {
    if (st.range === "custom") return [st.from, st.to];
    const to = Date.now();
    return [to - RANGES[st.range] * DAY_MS, to];
  }

  function setMsg(text, style) {
    const m = $("#js-msg");
    m.hidden = !text;
    m.className = "js-msg" + (style ? " " + style : "");
    m.textContent = text || "";
  }

  function clearTables() {
    for (const id of ["#js-jobs", "#js-groups"]) { $(id).tHead.replaceChildren(); $(id).tBodies[0].replaceChildren(); }
    $("#js-stats").replaceChildren();
    $("#js-updated").textContent = "";
    $("#js-updated").className = "last-updated";
    $("#js-scatter-wrap").replaceChildren();   // dots from the old data must not stay up, even if the fetch fails
    scatter = null;
    $("#js-more").hidden = true;
  }

  const BUSY_WAIT_MS = 90000;      // a first 90 day load takes about 25 s, and another one may be ahead of it
  let loadSeq = 0;
  // fresh: ask sacct now, even if the server's rows are seconds old. retry: set by load() itself.
  async function load(fresh, retry) {
    retry = retry || { since: Date.now(), failed: 0, msg: "" };
    const seq = ++loadSeq;
    const sig = dataSig();
    if (st.dataFor !== sig) clearTables();
    const [from, to] = bounds();
    if (!(from < to) || to - from > 90 * DAY_MS) {
      setMsg("The range must be at most 90 days, with From before To.", "bad");
      return;
    }
    setMsg(retry.msg || "Loading jobs from sacct…" +
      (to - from > 30 * DAY_MS ? " The first load of a long range can take half a minute." : ""));
    let res, body = null;
    try {
      res = await fetch(C.jobsQuery(from, to, st.gpus) + (fresh ? "&fresh=1" : ""), { cache: "no-store" });
      body = await res.json().catch(() => null);
    } catch (e) {
      if (seq === loadSeq) setMsg("Could not reach the server: " + e.message, "bad");
      return;
    }
    if (seq !== loadSeq) return;
    if (res.status === 503) {
      // Retry-After means busy: another request is using sacct. Without it, sacct itself failed.
      const after = Number(res.headers.get("Retry-After")), wait = after || 2, waited = Date.now() - retry.since;
      if (after && waited >= BUSY_WAIT_MS) {
        setMsg("sacct is still busy after " + Math.round(waited / 1000) + " s. Press Reload to try again.", "bad");
        return;
      }
      if (after || retry.failed < 3) {
        const msg = after ? "Another request is using sacct. Waiting for it" +
            (waited >= 1000 ? " (" + Math.round(waited / 1000) + " s so far)…" : "…")
          : "sacct did not answer (" + ((body && body.error) || res.statusText) + "), retrying in " + wait + " s…";
        setMsg(msg);
        const next = { since: retry.since, failed: retry.failed + (after ? 0 : 1), msg };
        setTimeout(() => { if (seq === loadSeq) load(fresh, next); }, wait * 1000);
        return;
      }
    }
    if (!res.ok || !body || !Array.isArray(body.jobs)) {
      setMsg("Request failed (" + res.status + "): " + ((body && body.error) || res.statusText), "bad");
      return;
    }
    st.data = body;
    st.totalHours = C.totalGpuHours(body.jobs);
    st.dataFor = sig;
    st.nowS = body.generated_at / 1000;
    st.cache = null;
    setMsg(body.truncated ? "Showing the newest " + C.fmtNum(body.jobs.length) + " of " + C.fmtNum(body.total) +
      (body.gpu_only ? " GPU jobs in this range" : " jobs in this range") + ". Narrow the range to see the rest." : null, body.truncated ? "warn" : "");
    render();
  }

  function filtered() {
    const f = { gpus: st.gpus, minGpuHours: st.mingh, metric: st.metric, below: st.below, above: st.above };
    const sig = JSON.stringify([st.q, f]);
    if (!st.cache || st.cache.sig !== sig) {
      st.cache = { sig, rows: C.filterRows(st.data.jobs, st.q, f, st.nowS) };
    }
    return st.cache.rows;
  }

  // ------------------------------------------------------------------ render: shared

  function syncControls() {
    const press = (sel, v) => document.querySelectorAll(sel + " button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.v === String(v))));
    press("#js-range", st.showCustom ? "custom" : st.range);
    press("#js-gpus", st.gpus);
    press("#js-mingh", st.mingh);
    press("#js-view", st.view);
    press("#js-by", st.by);
    press("#js-size", st.size);
    press("#js-split", st.split);
    document.querySelectorAll("#js-preset button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.x === st.x && b.dataset.y === st.y)));
    $("#js-x").value = st.x;
    $("#js-y").value = st.y;
    $("#js-custom").hidden = !(st.range === "custom" || st.showCustom);
    if (st.range === "custom" && !st.showCustom && st.from && st.to) {
      $("#js-from").value = localInput(st.from);
      $("#js-to").value = localInput(st.to);
    }
    if ($("#js-q").value !== st.q) $("#js-q").value = st.q;
    $("#js-metric").value = st.metric;
    const cap = (C.FILTER_METRICS.find((m) => m.key === st.metric) || {}).max;
    for (const id of ["#js-below", "#js-above"]) {
      if (cap) $(id).setAttribute("max", cap); else $(id).removeAttribute("max");
    }
    $("#js-below").value = st.below == null ? "" : st.below;
    $("#js-above").value = st.above == null ? "" : st.above;
    $("#js-grouping").hidden = st.view === "jobs";
    $("#js-mode").value = st.by;
    $("#js-per").checked = st.per;
    ui.sync();
    $("#js-famwarn").hidden = !(st.view !== "jobs" && st.by === "family");
    const ready = st.dataFor === dataSig();
    $("#js-jobs-wrap").hidden = !ready || st.view !== "jobs";
    $("#js-groups-wrap").hidden = !ready || st.view !== "groups";
    $("#js-scatter-wrap").hidden = st.view !== "scatter";
    $("#js-sc-bar").hidden = st.view !== "scatter";
    if (st.view === "scatter") $("#js-more").hidden = true;
  }

  function localInput(ms) {
    const d = new Date(ms);
    const p = (n) => String(n).padStart(2, "0");
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + "T" + p(d.getHours()) + ":" + p(d.getMinutes());
  }

  function renderTime() {
    const d = st.data, at = d.sacct_at || d.generated_at, min = Math.floor((d.generated_at - at) / 60000);
    $("#js-updated").textContent = "sacct at " + new Date(at).toLocaleTimeString("en-GB", { hour12: false }) +
      (d.stale ? " (" + (min < 1 ? "under 1" : min) + " min old, could not refresh)" : "");
    $("#js-updated").className = "last-updated" + (d.stale ? " js-ts-status bad" : "");
  }

  function render() {
    if ($("#js-main").hidden) return;       // Job and Compare have their own URLs.
    writeUrl();
    syncControls();
    if (!st.data || st.dataFor !== dataSig()) return;
    renderTime();                           // together with the rows it describes
    const rows = filtered();
    if (st.view === "groups") renderGroups(rows);
    else if (st.view === "scatter") renderScatter(rows);
    else renderJobs(rows);
    fitTable();
  }

  // ------------------------------------------------------------------ render: scatter

  let scatter = null;
  function renderScatter(rows) {
    scatter = window.JobstatsScatter.render($("#js-scatter-wrap"), rows, {
      mode: st.by, perUser: st.per, size: st.size, split: st.split === "1", x: st.x, y: st.y, onOpen: openJob,
    });
    renderStats(rows, C.aggregate(rows));
  }

  // Kept in the history entry, so a page's back link still works after Back and Forward.
  const cameFrom = () => ({ from: $("#js-compareview").hidden ? "list" : "compare" });
  const backFrom = () => (history.state && history.state.from) || null;

  // Same route a job link takes: in place with history, or a new tab on Ctrl/Cmd.
  function openJob(r, newTab) {
    if (newTab) { window.open(jobHref(r), "_blank", "noopener"); return; }
    history.pushState(cameFrom(), "", jobHref(r));
    window.scrollTo(0, 0);
    route();
  }

  function stat(label, value) {
    return el("span", null, el("b", null, value), " " + label);
  }

  // ------------------------------------------------------------------ render: jobs

  function renderJobs(rows) {
    const sorted = C.sortRows(rows, st.sort, st.dir);
    const agg = C.aggregate(rows);
    const cols = ui.columns();
    const table = $("#js-jobs");
    const thead = table.tHead;
    thead.replaceChildren(sortHead(cols, st.sort, st.dir, "data-k"));
    const tot = el("tr", { class: "js-total" });
    for (const c of cols) {
      const value = c.tot ? c.tot(agg, rows) : "";
      tot.append(el("th", { class: c.n ? "n" : c.cls, title: c.k === "name" ? value : c.ttl }, value));
    }
    thead.append(tot);
    const body = table.tBodies[0];
    const frag = document.createDocumentFragment();
    for (const r of sorted.slice(0, st.limit)) frag.append(rowEl(r, cols));
    if (!sorted.length) {
      frag.append(el("tr", null, el("td", { colspan: cols.length, class: "js-dim" },
        "No jobs match. Clear the search or a filter, or widen the range.")));
    }
    body.replaceChildren(frag);
    const more = $("#js-more");
    more.hidden = sorted.length <= st.limit;
    more.textContent = "Show " + PAGE + " more (" + C.fmtNum(sorted.length - st.limit) + " left)";
    renderStats(rows, agg);
  }

  function renderStats(rows, agg) {
    $("#js-stats").replaceChildren(stat("jobs shown", C.fmtNum(rows.length)),
      stat("GPU-h", C.fmtGpuHours(agg.gpu_hours)), ui.summary(rows, agg, share(agg.summarized_share)));
  }

  function fitTable(resized) {
    if (st.view === "scatter" || $("#js-main").hidden) return;
    const box = $("#js-" + st.view + "-wrap");
    const table = $("#js-" + st.view);
    // Measure new columns at their normal width, before reserving space for long names.
    const count = table.tHead.rows[0]?.children.length;
    if (resized || box.dataset.columns !== String(count)) box.classList.remove("js-wide");
    box.dataset.columns = String(count);
    const wide = table.offsetWidth > box.clientWidth;
    box.classList.toggle("js-wide", wide);
    if (wide) box.setAttribute("tabindex", "0"); else box.removeAttribute("tabindex");
  }

  // ------------------------------------------------------------------ render: groups

  const GCOLS = [
    { k: "key", def: true, fixed: true, h: "Group", v: (g) => String(g.label).toLowerCase() },
    { k: "users", def: true, fixed: true, h: "User", v: (g) => g.users[0][0],
      htitle: "Sort by the user with the most jobs, breaking ties by name" },
    { k: "jobs", def: true, h: "Jobs", n: 1, v: (g) => g.agg.jobs },
    { k: "gpu_hours", def: true, h: "GPU-h", n: 1, v: (g) => g.agg.gpu_hours },
    { k: "share", def: true, h: "Share", n: 1, v: (g) => g.share,
      htitle: "Share of loaded GPU-hours before search and filters" },
    { k: "gpu_pct", def: true, h: "GPU %", n: 1, v: (g) => g.agg.gpu_pct.mean, htitle: MEAN_TITLE },
    { k: "inactive", def: true, h: "Inactive GPU-h", n: 1, v: (g) => g.agg.inactive_gpu_hours,
      htitle: "Estimated from duty on reporting GPUs" },
    { k: "tc", def: true, h: "TC", n: 1, v: (g) => g.agg.tc.mean, htitle: MEAN_TITLE + ". Marked under " + C.LOW_TC_PCT + "%" },
    { k: "lowtc", h: "Low TC GPU-h", n: 1, v: (g) => g.agg.low_tc_gpu_hours },
    { k: "failed", h: "Failed", n: 1, v: (g) => g.agg.failed_jobs },
    { k: "short", h: "Short", n: 1, v: (g) => g.agg.short_jobs },
    { k: "failed_h", h: "Failed GPU-h", n: 1, v: (g) => g.agg.failed_gpu_hours },
    { k: "over_h", h: "Over-requesting GPU-h / jobs", n: 1, v: (g) => g.agg.over_req_gpu_hours },
    { k: "states", h: "Job states", nosort: true },
    { k: "summarized_share", h: "Summarized", n: 1, v: (g) => g.agg.summarized_share,
      htitle: "Jobs with a summary, their GPU-hours, and the share of the group's GPU-hours" },
    { k: "spread", nosort: true, h: "GPU % per job", htitle: "One dot per job; ticks at p10 and p90, heavy tick at the median (3+ jobs)" },
    { k: "sm", h: "SM", n: 1, v: (g) => g.agg.sm.mean, htitle: MEAN_TITLE },
    { k: "dram", h: "DRAM", n: 1, v: (g) => g.agg.dram.mean, htitle: MEAN_TITLE },
    { k: "occ", h: "OCC", n: 1, v: (g) => g.agg.occ.mean, htitle: "SM occupancy. " + MEAN_TITLE },
    { k: "fp32", h: "FP32", n: 1, v: (g) => g.agg.fp32.mean, htitle: MEAN_TITLE },
    { k: "int", h: "INT", n: 1, v: (g) => g.agg.int.mean, htitle: MEAN_TITLE },
    { k: "power_w", h: "Power W", n: 1, v: (g) => g.agg.power_w.mean, htitle: "Mean power per GPU. " + MEAN_TITLE },
    { k: "cpu_eff", h: "CPU eff", n: 1, v: (g) => g.agg.cpu_eff.mean, htitle: "CPU-seconds used / allocated" },
    { k: "gpu_mem", h: "GPU mem peak", n: 1, v: (g) => g.agg.gpu_mem_peak_pct && g.agg.gpu_mem_peak_pct.max,
      htitle: "Median and max of per-job peak %" },
    { k: "cpu_mem", h: "CPU mem peak", n: 1, v: (g) => g.agg.cpu_mem_peak_pct && g.agg.cpu_mem_peak_pct.max,
      htitle: "Median and max of per-job peak %" },
    { k: "fp16", h: "FP16", n: 1, v: (g) => g.agg.fp16_seen, htitle: "Share of jobs with nonzero FP16 activity seen" },
    { k: "fp64", h: "FP64", n: 1, v: (g) => g.agg.fp64_seen, htitle: "Share of jobs with nonzero FP64 activity seen" },
    { k: "coverage", h: "Coverage", n: 1, v: (g) => g.agg.coverage,
      htitle: "GPU-seconds with a GPU % value / allocated GPU-seconds, jobs with a summary" },
  ];
  const GCOLKEYS = GCOLS.filter((c) => c.v).map((c) => c.k);

  const ui = window.JobstatsUI.create(el, st, { jobs: COLS, groups: GCOLS }, update, () =>
    update(st.view === "jobs" ? { sort: DEF.sort, dir: DEF.dir } : { gsort: DEF.gsort, gdir: DEF.gdir }));

  function sortGroups(groups) {
    if (st.gsort === "gpu_hours" && st.gdir === "desc") return groups; // already in this order
    const c = GCOLS.find((x) => x.k === st.gsort);
    if (!c || !c.v) return groups;
    const d = st.gdir === "asc" ? 1 : -1;
    return groups.slice().sort((a, b) => {
      const x = c.v(a), y = c.v(b);
      if (x == null && y == null) return b.agg.gpu_hours - a.agg.gpu_hours;
      if (x == null) return 1;
      if (y == null) return -1;
      if (x === y) return b.agg.gpu_hours - a.agg.gpu_hours;
      return (x < y ? -1 : 1) * d;
    });
  }

  function strip(values, sp) {
    const W = 130, H = 20, L = 3, pw = W - 6;
    const X = (v) => (L + Math.max(0, Math.min(100, v)) / 100 * pw).toFixed(1);
    const svg = svgEl("svg", { class: "js-strip", viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img",
                               "aria-label": "GPU % per job: p10 " + C.fmtPct(sp.p10) + ", median " + C.fmtPct(sp.median) + ", p90 " + C.fmtPct(sp.p90) });
    svg.append(svgEl("line", { class: "ax", x1: L, x2: L + pw, y1: 10, y2: 10 }));
    for (const t of [0, 50, 100]) svg.append(svgEl("line", { class: "ax", x1: X(t), x2: X(t), y1: 6, y2: 14 }));
    values.forEach((v, i) => svg.append(svgEl("circle", { class: "dot", cx: X(v), cy: 5 + ((i * 7919) % 11), r: 2 })));
    for (const q of [sp.p10, sp.p90]) svg.append(svgEl("line", { class: "q", x1: X(q), x2: X(q), y1: 2, y2: 18 }));
    svg.append(svgEl("line", { class: "med", x1: X(sp.median), x2: X(sp.median), y1: 0, y2: 20 }));
    return svg;
  }

  function spreadTitle(sp, fmt) {
    return sp ? "per job: p10 " + fmt(sp.p10) + " · median " + fmt(sp.median) + " · p90 " + fmt(sp.p90) : null;
  }

  function namesText(g, limit) {
    const shown = limit ? g.names.slice(0, limit) : g.names;
    return (g.names.length > 1 ? g.names.length + " names: " : "") + shown.map(([n, k]) => n + " (" + k + ")").join(", ") +
      (limit && g.names.length > limit ? ", +" + (g.names.length - limit) + " more (expand to list all)" : "");
  }

  const usersText = (g) => g.users.map(([name, n]) => (name || DASH) + " (" + n + ")").join(", ");

  function groupValue(g, c, shown) {
    const a = g.agg;
    switch (c.k) {
      case "key": {
        const label = el("span", { class: "js-key", title: String(g.label) }, st.open.has(g.key) ? "▾ " : "▸ ", g.label || DASH);
        if (g.names.length > 1) label.append(el("span", { class: "js-dim", title: namesText(g, 5) }, " · " + g.names.length + " names"));
        return label;
      }
      case "users": return g.users.length === 1 ? g.users[0][0] || DASH :
        el("span", { title: usersText(g) }, g.users.length + " users");
      case "jobs": return C.fmtNum(a.jobs) +
        (a.failed_jobs && !shown.has("failed") ? " · " + C.fmtNum(a.failed_jobs) + " failed" : "") +
        (a.short_jobs && !shown.has("short") ? " · " + C.fmtNum(a.short_jobs) + " short" : "");
      case "failed": case "short": return C.fmtNum(c.v(g));
      case "gpu_hours": case "inactive": case "lowtc": case "failed_h": return C.fmtGpuHours(c.v(g));
      case "over_h": return C.fmtGpuHours(a.over_req_gpu_hours) + " / " + C.fmtNum(a.over_req_jobs);
      case "states": return Object.entries(g.jobStates).sort((x, y) => y[1] - x[1]).map(([s, n]) => n + " " + s).join(", ");
      case "summarized_share": return "ok " + (a.states.ok || 0) + "/" + a.jobs + " · " +
        C.fmtGpuHours(a.summarized_gpu_hours) + " h (" + share(a.summarized_share) + ")";
      case "share": return g.share == null ? DASH : C.fmtPct(g.share * 100);
      case "gpu_pct": return duty(a.gpu_pct.mean);
      case "spread": {
        const sp = a.gpu_pct.spread;
        if (!sp) return g.gpuPctValues.length ? "fewer than 3 jobs" : DASH;
        return el("span", { class: "js-spread", title: spreadTitle(sp, C.fmtPct) },
          strip(g.gpuPctValues, sp), C.fmtPct(sp.median, 0));
      }
      case "gpu_mem": return peak2(a.gpu_mem_peak_pct);
      case "cpu_mem": return peak2(a.cpu_mem_peak_pct);
      case "fp16": case "fp64": case "coverage": return share(c.v(g));
      default: return c.k === "power_w" ? C.fmtNum(c.v(g)) : C.fmtPct(c.v(g));
    }
  }

  function groupCell(g, c, shown) {
    const m = g.agg[c.k];
    const low = c.k === "tc" && m.mean != null && m.mean < C.LOW_TC_PCT;
    const truncated = c.k === "share" && st.data.truncated;
    const title = truncated ? c.htitle + " (truncated response)" :
      c.k === "gpu_pct" && m.mean == null ? "No summarized job reported duty" :
      m && spreadTitle(m.spread, c.k === "power_w" ? C.fmtNum : C.fmtPct);
    const value = groupValue(g, c, shown);
    return el("td", { class: low ? "n js-low-tc" : c.n ? "n" : null,
                      "data-label": c.h + (truncated ? "*" : ""), title: title || null },
      low ? el("span", null, value) : value);
  }

  function groupDetail(g, shown) {
    const summary = el("dl", { class: "js-summary" });
    for (const c of GCOLS) {
      if (c.fixed || (shown.has("jobs") && ["failed", "short"].includes(c.k))) continue;
      if (shown.has(c.k) && !["lowtc", "over_h", "failed_h", "states", "summarized_share", "coverage", "spread"].includes(c.k)) continue;
      summary.append(el("div", null, el("dt", null, c.h), el("dd", null, groupValue(g, c, shown))));
    }
    return el("div", { class: "js-detail" }, summary,
      el("p", null, el("b", null, "Users "), usersText(g)),
      el("p", null, el("b", null, "Names "), namesText(g, 0)),
      el("div", { class: "js-scroll", tabindex: "0", "aria-label": "Member jobs" }, memberTable(g)));
  }

  function memberTable(g) {
    const cols = MEMBER_COLS.filter((c) => (c.k !== "name" || st.by !== "name") &&
      (c.k !== "pick" || st.data.timeseries));
    const rows = C.sortRows(g.rows, "end", "desc");
    const t = el("table", { class: "js-table" });
    const head = el("tr");
    for (const c of cols) head.append(el("th", { class: c.n ? "n" : null }, c.h));
    t.append(el("thead", null, head));
    const body = el("tbody");
    for (const r of rows.slice(0, MEMBER_LIMIT)) body.append(rowEl(r, cols));
    if (rows.length > MEMBER_LIMIT) {
      body.append(el("tr", null, el("td", { colspan: cols.length, class: "js-dim" },
        "+" + C.fmtNum(rows.length - MEMBER_LIMIT) + " more jobs; narrow the search to list them")));
    }
    t.append(body);
    return t;
  }

  function renderGroups(rows) {
    const groups = sortGroups(C.groupRows(rows, st.by, st.per, st.totalHours));
    const cols = ui.columns(), shown = new Set(cols.map((c) => c.k));
    $("#js-groups").tHead.replaceChildren(sortHead(cols, st.gsort, st.gdir, "data-g"));

    // Reuse the group sums for the header. A second aggregate would sort every metric again.
    const fold = st.by === "family" && st.gsort === "gpu_hours" && st.gdir === "desc";
    let started = 0, hours = 0, okHours = 0, small = 0, smallHours = 0;
    for (const { agg: a } of groups) {
      started += a.jobs;
      hours += a.gpu_hours;
      okHours += a.summarized_gpu_hours;
      if (fold && a.gpu_hours < 1) { small++; smallHours += a.gpu_hours; }
    }
    const tail = small >= 2 ? groups.length - small : groups.length;
    const count = st.unfold ? groups.length : tail;
    const frag = document.createDocumentFragment();
    if (!groups.length) {
      frag.append(el("tr", null, el("td", { colspan: cols.length, class: "js-dim" }, "No jobs match the search and filters.")));
    }
    for (let i = 0; i <= Math.min(count, st.glimit); i++) {
      if (i === tail && small >= 2) {
        const button = el("button", { type: "button", class: "js-fold", "aria-expanded": String(!!st.unfold),
          onclick: () => {
            st.unfold = !st.unfold;
            st.glimit = Math.max(st.glimit, tail + GPAGE);
            render();
            $("#js-groups .js-fold")?.focus({ preventScroll: true });
          } },
          C.fmtNum(small) + " smaller groups, " + C.fmtGpuHours(smallHours) + " GPU-h");
        frag.append(el("tr", null, el("td", { colspan: cols.length }, button)));
      }
      if (i >= count || i >= st.glimit) break;
      const g = groups[i], open = st.open.has(g.key);
      const tr = el("tr", { class: "js-grow-row" + (open ? " js-open" : ""), tabindex: "0", "aria-expanded": String(open) });
      tr.dataset.key = String(g.key);
      for (const c of cols) tr.append(groupCell(g, c, shown));
      frag.append(tr);
      if (open) frag.append(el("tr", { class: "js-sub" }, el("td", { colspan: cols.length }, groupDetail(g, shown))));
    }
    $("#js-groups").tBodies[0].replaceChildren(frag);
    const more = $("#js-more");
    more.hidden = count <= st.glimit;
    more.textContent = "Show " + GPAGE + " more groups (" + C.fmtNum(count - st.glimit) + " left" +
      (count < groups.length ? ", then " + C.fmtNum(small) + " under 1 GPU-h)" : ")");
    $("#js-stats").replaceChildren(stat("groups", C.fmtNum(groups.length)), stat("jobs", C.fmtNum(started)),
      ui.summary(rows, null, share(hours ? okHours / hours : null)));
  }

  // ------------------------------------------------------------------ job view

  const NO_DETAIL = {
    short: "The job ran under 60 s, too short for jobstats to write a summary.",
    none: "jobstats found no Prometheus data for this job, so the summary has no numbers.",
    missing: "No summary is stored for this job. Jobs that ended before the summary hook went live " +
             "(29 Oct 19:10 UTC) have none.",
    invalid: "The stored summary could not be decoded",
  };

  function bar(v, color) {
    const w = Math.max(0, Math.min(100, v));
    return el("span", { class: "js-bar", "aria-hidden": "true" },
      el("span", { class: "js-bar-fill", style: "width:" + w.toFixed(1) + "%;background:" + color }));
  }

  function barCell(v, color) {
    return el("span", { class: "js-barcell" }, el("span", { class: "js-bv" }, C.fmtPct(v)),
      v == null ? null : bar(v, color));
  }

  function memText(used, total, pct) {
    if (used == null) return DASH;
    return C.fmtGB(used).replace(" GB", "") + " / " + C.fmtGB(total) + (pct == null ? "" : " (" + C.fmtPct(pct, 0) + ")");
  }

  const seenText = (v) => (v == null ? DASH : v ? "yes" : "no");
  const rate = (v) => (v == null ? DASH : v.toFixed(v < 10 ? 2 : 1));

  // Per-GPU columns. `more` columns appear after "More columns".
  const GPU_COLS = [
    { k: "node", label: "Node", multi: true, cell: (g) => g.node },
    { k: "minor", label: "GPU", n: true, cell: (g) => g.minor },
    { k: "gpu_pct", label: "GPU %", cell: (g) => duty(g.gpu_pct),
      mean: (m) => duty(m.gpu_pct) },
    { k: "sm", label: "SM %", cell: (g) => barCell(g.sm, "var(--accent)"), mean: (m) => barCell(m.sm, "var(--accent)") },
    { k: "tc", label: "TC %", n: true, cell: (g) => C.fmtPct(g.tc), mean: (m) => C.fmtPct(m.tc) },
    { k: "dram", label: "DRAM %", n: true, cell: (g) => C.fmtPct(g.dram), mean: (m) => C.fmtPct(m.dram) },
    { k: "occ", label: "OCC %", n: true, cell: (g) => C.fmtPct(g.occ), mean: (m) => C.fmtPct(m.occ) },
    { k: "fp32", label: "FP32 %", n: true, cell: (g) => C.fmtPct(g.fp32), mean: (m) => C.fmtPct(m.fp32) },
    { k: "int", label: "INT %", n: true, cell: (g) => C.fmtPct(g.int), mean: (m) => C.fmtPct(m.int) },
    { k: "mem", label: "GPU mem peak", n: true, title: "Peak used / total, 1024^3 bytes per GB",
      cell: (g) => memText(g.mem_used_b, g.mem_total_b, g.mem_pct),
      mean: (m) => (m.mem_peak_b == null ? DASH : "max " + C.fmtGB(m.mem_peak_b) + " (" + C.fmtPct(m.mem_peak_pct, 0) + ")") },
    { k: "power_w", label: "Power W", n: true, cell: (g) => C.fmtNum(g.power_w), mean: (m) => C.fmtNum(m.power_w) },
    { k: "temp_c", label: "Temp °C", n: true, cell: (g) => C.fmtNum(g.temp_c), mean: (m) => C.fmtNum(m.temp_c) },
    { k: "fp16", label: "FP16 seen", more: true, title: "Any FP16 activity (max > 0) during the run",
      cell: (g) => seenText(g.fp16_seen), mean: (m) => seenText(m.fp16_seen) },
    { k: "fp64", label: "FP64 seen", more: true, title: "Any FP64 activity (max > 0) during the run",
      cell: (g) => seenText(g.fp64_seen), mean: (m) => seenText(m.fp64_seen) },
    { k: "nvrx", label: "NVLink rx", n: true, more: true, title: "Mean GB/s (1024^3 bytes)",
      cell: (g) => rate(g.nvlink_rx_gbs), mean: (m) => rate(m.nvlink_rx_gbs) },
    { k: "nvtx", label: "NVLink tx", n: true, more: true, title: "Mean GB/s (1024^3 bytes)",
      cell: (g) => rate(g.nvlink_tx_gbs), mean: (m) => rate(m.nvlink_tx_gbs) },
    { k: "pcrx", label: "PCIe rx", n: true, more: true, title: "Mean GB/s (1024^3 bytes)",
      cell: (g) => rate(g.pcie_rx_gbs), mean: (m) => rate(m.pcie_rx_gbs) },
    { k: "pctx", label: "PCIe tx", n: true, more: true, title: "Mean GB/s (1024^3 bytes)",
      cell: (g) => rate(g.pcie_tx_gbs), mean: (m) => rate(m.pcie_tx_gbs) },
  ];

  function gpuSection(nodes, showMore, row) {
    const t = C.gpuTable(nodes);
    if (!t.gpus.length) return null;
    // the mean row shows the API's job values, so it matches the header and the Explorer exactly
    for (const k of C.MEAN_KEYS) if (row && row[k] !== undefined) t.summary[k] = row[k];
    const multi = Object.keys(nodes).length > 1;
    const cols = GPU_COLS.filter((c) => (!c.multi || multi) && (!c.more || showMore));
    const th = (c) => el("th", { class: c.n ? "n" : null, title: c.title || null, scope: "col" }, c.label);
    const meanRow = el("tr", { class: "js-total" }, ...cols.map((c, i) =>
      el("th", { class: c.n && i ? "n" : null }, i === 0 ? "job mean" : c.mean ? c.mean(t.summary) : "")));
    const body = t.gpus.map((g) => el("tr", { class: g.gpu_pct != null && g.gpu_pct < C.LOW_DUTY_PCT ? "js-low" : null },
      ...cols.map((c) => el("td", { class: c.n ? "n" : null }, c.cell(g)))));
    const table = el("table", { class: "js-table js-gputable" },
      el("thead", null, el("tr", null, ...cols.map(th)), meanRow), el("tbody", null, ...body));
    return { table, count: t.gpus.length };
  }

  function cpuSection(nodes) {
    const rows = C.nodeRows(nodes);
    if (!rows.length) return null;
    return el("table", { class: "js-table" },
      el("thead", null, el("tr", null,
        el("th", { scope: "col" }, "Node"), el("th", { class: "n", scope: "col" }, "CPUs"),
        el("th", { scope: "col" }, "CPU eff"),
        el("th", { class: "n", scope: "col", title: "Peak used / allocated, 1024^3 bytes per GB" }, "CPU mem peak"),
        el("th", { class: "n", scope: "col" }, "GPUs"))),
      el("tbody", null, ...rows.map((r) => el("tr", null,
        el("td", null, r.node), el("td", { class: "n" }, C.fmtNum(r.cpus)),
        el("td", null, barCell(r.cpu_eff, "var(--accent)")),
        el("td", { class: "n" }, memText(r.mem_peak_b, r.mem_total_b, r.mem_pct)),
        el("td", { class: "n" }, String(r.gpus))))));
  }

  // ------------------------------------------------------------------ job time series

  const ctl = (label, input) => el("label", { class: "js-ctl" }, el("span", { class: "js-lbl" }, label), input);

  function tsSwatch(style) {
    const s = svgEl("svg", { class: "js-ts-sw", viewBox: "0 0 18 4", width: "18", height: "4", "aria-hidden": "true" });
    const line = svgEl("line", { x1: "0", x2: "18", y1: "2", y2: "2", stroke: style.color, "stroke-width": "3" });
    if (style.dash) line.setAttribute("stroke-dasharray", style.dash);
    s.append(line);
    return s;
  }

  let tsSeq = 0;
  // Reuse the section on "More columns" so loaded charts stay in place.
  function tsSection(r) {
    if (!st.job || !st.job.timeseries || r.not_started) return null;
    if (st.ts && st.ts.key === r.key) return st.ts.el;
    const res = el("select", { "aria-label": "Resolution" },
      ...C.TS_STEPS.map(([val, label]) => el("option", { value: val }, label)));
    res.value = "auto";
    const agg = el("select", { "aria-label": "Aggregation" },
      el("option", { value: "avg" }, "Average"), el("option", { value: "max" }, "Peak"));
    const syncAgg = () => {
      agg.disabled = res.value === "30" || res.value === "auto";
      agg.title = agg.disabled ? (res.value === "30" ? "30 s is one raw sample per point" : "auto always averages") : "";
    };
    res.addEventListener("change", syncAgg);
    syncAgg();
    const btn = el("button", { type: "button", class: "js-ts-go" }, "Generate time-series plots");
    const status = el("p", { class: "js-ts-status", "aria-live": "polite" },
      "Choose a resolution and press the button. Nothing is fetched before that.");
    const chips = el("div", { class: "js-ts-chips", role: "group", "aria-label": "GPUs shown", hidden: true });
    const charts = el("div");

    btn.addEventListener("click", async () => {
      const seq = ++tsSeq;
      const aggVal = agg.disabled ? "avg" : agg.value;
      btn.disabled = true;
      btn.textContent = "Loading…";
      status.className = "js-ts-status";
      status.textContent = "Querying Prometheus…";
      let res2, data = null, failure = null;
      try {
        res2 = await fetch("api/jobstats/job/" + encodeURIComponent(r.jobid) + "/timeseries?submit=" +
          encodeURIComponent(r.submit) + "&step=" + encodeURIComponent(res.value) + "&agg=" + aggVal, { cache: "no-store" });
        data = await res2.json().catch(() => null);
        if (!res2.ok || !data || !data.charts) {
          failure = ((data && data.error) || res2.statusText || "request failed") + " (" + res2.status + ")";
        }
      } catch (e) {
        failure = "Could not reach the server: " + e.message;
      }
      if (seq !== tsSeq) return;
      btn.disabled = false;
      btn.textContent = "Generate time-series plots";
      if (failure) {
        status.className = "js-ts-status bad";
        status.textContent = "Time series: " + failure;
        chips.hidden = true;
        charts.replaceChildren();
        return;
      }
      const points = Math.floor((data.end - data.start) / data.step_s) + 1;
      status.textContent = C.tsStepText(data) + ", " + points + " points" +
        (r.end == null ? ". The job is still running; the charts end now." : ".");
      const labels = C.tsGpuLabels(data.gpus);
      const handle = window.JobstatsCharts.render(charts, data, labels,
        { gpuCharts: r.alloc_gpus > 0 || data.gpus.length > 0, allocGpus: r.alloc_gpus });
      chips.replaceChildren();
      chips.hidden = data.gpus.length < 2;
      for (const g of data.gpus) {
        const chip = el("button", { type: "button", class: "js-chip js-ts-chip", "aria-pressed": "true" },
          tsSwatch(handle.styles[g.key]), labels[g.key]);
        chip.addEventListener("click", () => {
          const on = chip.getAttribute("aria-pressed") !== "true";
          chip.setAttribute("aria-pressed", on ? "true" : "false");
          handle.setVisible(g.key, on);
        });
        chips.append(chip);
      }
    });

    const section = el("section", { class: "js-ts", "aria-label": "Time series" },
      el("div", { class: "js-sechead" }, el("h3", null, "Time series"),
        el("span", { class: "js-hint" }, "One line per GPU. Hover a chart to read the values at that time and highlight " +
          "the nearest GPU in every chart; click a GPU chip to hide or show it.")),
      el("div", { class: "js-ts-bar" }, ctl("Resolution", res), ctl("Aggregation", agg), btn),
      status, chips, charts);
    st.ts = { key: r.key, el: section };
    return section;
  }

  // ------------------------------------------------------------------ compare page

  let cmpSeq = 0;
  let cmp = null;              // the drawn comparison: {search, body}; coming back to its URL redraws it
  let cmpChart = null;

  // draw: true only when the Explorer's Compare button opened the page.
  function showCompare(want, draw) {
    cmpSeq++;
    jobSeq++;
    cmpChart = null;
    $("#js-main").hidden = true;
    $("#js-jobview").hidden = true;
    const v = $("#js-compareview");
    v.hidden = false;
    const back = el("a", { href: "jobstats" }, "← all jobs");
    back.addEventListener("click", (e) => {
      if (backFrom()) { e.preventDefault(); history.back(); }
    });
    if (want.error) {
      v.replaceChildren(el("p", null, back), el("p", { class: "js-msg bad" }, want.error));
      return;
    }
    const res = el("select", { "aria-label": "Resolution" }, ...C.TS_STEPS.map(([val, label]) => el("option", { value: val }, label)));
    res.value = want.step;
    const agg = el("select", { "aria-label": "Aggregation" },
      el("option", { value: "avg" }, "Average"), el("option", { value: "max" }, "Peak"));
    agg.value = want.agg;
    const syncAgg = () => {
      agg.disabled = res.value === "30" || res.value === "auto";
      agg.title = agg.disabled ? (res.value === "30" ? "30 s is one raw sample per point" : "auto always averages") : "";
      if (agg.disabled) agg.value = "avg";
    };
    res.addEventListener("change", syncAgg);
    syncAgg();
    const btn = el("button", { type: "button", class: "js-ts-go" }, "Draw");
    const status = el("p", { class: "js-ts-status", "aria-live": "polite" }, "Press Draw to load the charts.");
    const table = el("div", { class: "js-scroll" });
    const charts = el("div", { class: "js-cmp-charts" });

    function show(body) {
      status.className = "js-ts-status";
      status.textContent = C.tsStepText(body) + ", the same for every job. Time counts from each job's start.";
      const mean = body.agg === "max" ? "mean of per-GPU peaks" : "mean across GPUs";
      status.textContent += " For multiple GPUs the line shows the " + mean + " and the band spans the lowest to highest GPU.";
      table.replaceChildren(compareTable(body.jobs));
      cmpChart = window.JobstatsCompare.render(charts, body);
    }

    async function load() {
      const seq = ++cmpSeq;
      const search = C.compareSearch(want.jobs, res.value, agg.value);
      history.replaceState(history.state, "", location.pathname + search);
      btn.disabled = true;
      status.className = "js-ts-status";
      status.textContent = "Loading…";
      let body = null, failure = null;
      for (let attempt = 0; ; attempt++) {
        let r = null;
        failure = null;
        try {
          r = await fetch("api/jobstats/compare?jobs=" + C.compareList(want.jobs) + "&step=" + res.value + "&agg=" + agg.value,
                          { cache: "no-store" });
          body = await r.json().catch(() => null);
          if (!r.ok || !body || !Array.isArray(body.jobs)) {
            failure = ((body && body.error) || r.statusText || "request failed") + " (" + r.status + ")";
          }
        } catch (e) {
          failure = "Could not reach the server: " + e.message;
        }
        if (seq !== cmpSeq) return;
        const wait = r && r.status === 503 && Number(r.headers.get("Retry-After"));
        if (!wait || attempt >= 3) break;
        status.textContent = "The server is busy, retrying in " + wait + " s…";
        await new Promise((done) => setTimeout(done, wait * 1000));
        if (seq !== cmpSeq) return;
      }
      btn.disabled = false;
      if (failure) {
        status.className = "js-ts-status bad";
        status.textContent = failure;
        charts.replaceChildren();
        cmpChart = null;
        return;
      }
      cmp = { search, body };
      show(body);
    }

    btn.addEventListener("click", load);
    table.append(compareTable(want.jobs));
    v.replaceChildren(el("p", null, back), el("h2", { class: "js-jobtitle" }, "Compare SM activity"),
      el("div", { class: "js-ts-bar js-cmp-ctl" }, ctl("Resolution", res), ctl("Aggregation", agg), btn),
      table, status, charts);
    if (draw) load();
    else if (cmp && cmp.search === location.search) show(cmp.body);
  }

  // jobs: response entries, or bare {jobid, submit} before the first Draw.
  function compareTable(jobs) {
    const cols = [["Job ID"], ["User"], ["Name"], ["State"], ["GPUs", "n"], ["Elapsed", "n"],
                  ["GPU %", "n", "From the stored job summary"], ["SM", "n", "From the stored job summary"]];
    const body = el("tbody");
    for (const j of jobs) {
      const r = j.row;
      const tr = el("tr", null, el("td", null, jobLink(j)));
      if (r) {
        tr.append(el("td", null, r.user || DASH), el("td", { class: "name", title: r.name }, r.name), el("td", null, stateCell(r.state)),
          el("td", { class: "n" }, String(r.alloc_gpus)), el("td", { class: "n" }, C.fmtElapsed(r.elapsed_s)),
          el("td", { class: "n", title: dutyTitle(r) }, duty(r.gpu_pct)), el("td", { class: "n" }, C.fmtPct(r.sm)));
      } else {
        tr.append(el("td", { colspan: cols.length - 1, class: "js-dim" }, j.error || "not loaded yet"));
      }
      body.append(tr);
    }
    return el("table", { class: "js-table" },
      el("thead", null, el("tr", null, ...cols.map(([h, cls, title]) => el("th", { class: cls || null, title: title || null }, h)))),
      body);
  }

  let jobSeq = 0;
  async function showJob(jobid, submit) {
    const seq = ++jobSeq;
    const current = () => seq === jobSeq;
    cmpSeq++;                                // drop a comparison still in flight
    cmpChart = null;
    $("#js-compareview").hidden = true;
    $("#js-main").hidden = true;
    const v = $("#js-jobview");
    v.hidden = false;
    const back = el("a", { href: "jobstats" },
      backFrom() === "compare" ? "← comparison" : "← all jobs");
    back.addEventListener("click", (e) => {
      if (backFrom()) { e.preventDefault(); history.back(); }
    });
    v.replaceChildren(el("p", null, back), el("p", { class: "js-dim" }, "Loading job " + jobid + "…"));
    let res, body = null;
    try {
      res = await fetch("api/jobstats/job/" + encodeURIComponent(jobid) + "?submit=" + encodeURIComponent(submit), { cache: "no-store" });
      body = await res.json().catch(() => null);
    } catch (e) {
      if (current()) v.replaceChildren(el("p", null, back), el("p", { class: "js-msg bad" }, "Could not reach the server: " + e.message));
      return;
    }
    if (!current()) return;
    if (!res.ok || !body || !body.job) {
      v.replaceChildren(el("p", null, back), el("p", { class: "js-msg bad" },
        "Job " + jobid + ": " + ((body && body.error) || res.statusText) + " (" + res.status + ")"));
      return;
    }
    st.job = body;
    st.ts = null;
    tsSeq++;                                 // drop a time-series response for the previous job
    renderJob(back);
  }

  function renderJob(back) {
    const body = st.job;
    const r = body.job;
    const nodes = body.nodes || {};
    st.nowS = st.nowS || Date.now() / 1000;
    const v = $("#js-jobview");
    const lc = C.lifecycle(r);
    const kv = (k, val) => el("div", null, el("span", { class: "k" }, k), el("span", { class: "v" }, val));
    const cmd = el("input", { type: "text", readonly: true, value: "jobstats " + r.jobid, "aria-label": "jobstats command" });
    const copy = el("button", { type: "button" }, "Copy");
    copy.addEventListener("click", () => {
      cmd.select();
      (navigator.clipboard ? navigator.clipboard.writeText(cmd.value) : Promise.reject())
        .then(() => { copy.textContent = "Copied"; }, () => { document.execCommand("copy"); copy.textContent = "Copied"; });
    });
    const ts = tsSection(r);
    const jump = ts && el("button", { type: "button", onclick: () => {
      ts.scrollIntoView();
      ts.querySelector(".js-ts-go").focus({ preventScroll: true });
    } }, "Time series ↓");
    const parts = [
      el("p", null, back),
      el("div", { class: "js-title-row" }, el("h2", { class: "js-jobtitle" }, r.name), jump),
      el("div", { class: "js-jobhead" },
        kv("Job ID", r.jobid + (r.jobid !== r.jobid_raw ? " (raw " + r.jobid_raw + ")" : "")),
        kv("User", r.user || DASH), kv("State", stateCell(r.state)), kv("Nodes", r.nodes.join(", ") || DASH),
        kv("Elapsed", C.fmtElapsed(r.elapsed_s)), kv("GPUs / CPUs", r.alloc_gpus + " / " + r.alloc_cpus),
        kv("GPU-hours", C.fmtGpuHours(r.gpu_hours)), kv("Summary", pill(r)),
        kv("GPU %", el("span", { title: dutyTitle(r) }, duty(r.gpu_pct))), kv("CPU eff", C.fmtPct(r.cpu_eff)),
        kv("Submit", fmtDateTime(r.submit)), kv("Start", lc.start == null ? lc.label : fmtDateTime(lc.start)),
        kv("End", lc.end == null ? lc.label : fmtDateTime(lc.end))),
      el("div", { class: "js-cmd" }, cmd, copy),
    ];
    if (r.summary_state !== "ok" || r.not_started) {
      const running = /^RUNNING/.test(r.state || "") && r.summary_state === "missing";
      const why = r.not_started ? "The job never started, so there is nothing to show."
        : running ? "The job is still running. Its jobstats summary is written when it ends."
        : (NO_DETAIL[r.summary_state] || "No summary.") + (r.summary_state === "invalid" ? " (" + (r.invalid_reason || "?") + ")." : "");
      parts.push(el("p", { class: "js-msg" }, why));
      if (ts) parts.push(ts);
      v.replaceChildren(...parts);
      return;
    }
    const gs = gpuSection(nodes, st.jobMore, r);
    for (const n of C.jobNotes(r)) parts.push(el("p", { class: "js-warn" }, n));
    if (gs) {
      const more = el("button", { type: "button", class: "js-chip", "aria-pressed": st.jobMore ? "true" : "false" },
        st.jobMore ? "Fewer columns" : "More columns");
      more.addEventListener("click", () => { st.jobMore = !st.jobMore; renderJob(back); });
      parts.push(el("div", { class: "js-sechead" }, el("h3", null, "GPUs (" + gs.count + ")"),
                    el("span", { class: "js-hint" }, "means over the run; a red edge marks GPUs under 20 % busy"), more),
                 el("div", { class: "js-scroll" }, gs.table));
    } else {
      parts.push(el("p", { class: "js-msg" }, r.alloc_gpus ? "The summary has no per-GPU values." : "No GPUs allocated."));
    }
    const cpu = cpuSection(nodes);
    if (cpu) parts.push(el("div", { class: "js-sechead" }, el("h3", null, "CPU and memory per node")),
                        el("div", { class: "js-scroll" }, cpu));
    if (ts) parts.push(ts);
    parts.push(el("p", { class: "js-note" },
      "Values in the tables come from the stored jobstats summary (JS1): one mean per GPU over the whole run. It has " +
      "no sample counts, so a mean assumes the sampled period represents the run." +
      (st.job.timeseries ? " Time series come from Prometheus at the resolution you choose." : "")));
    v.replaceChildren(...parts);
  }

  // ------------------------------------------------------------------ routing and events

  function route() {
    // An open drawer would leave the next page inert.
    document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    const p = new URLSearchParams(location.search);
    if (p.has("job")) { showJob(p.get("job"), p.get("submit") || ""); return; }
    const want = C.parseCompare(location.search);
    if (want) { showCompare(want, false); return; }
    jobSeq++;                                // drop any detail or compare response still in flight
    cmpSeq++;
    cmpChart = null;
    $("#js-jobview").hidden = true;
    $("#js-compareview").hidden = true;
    $("#js-main").hidden = false;
    readUrl();
    if (st.data && st.dataFor === dataSig()) render();
    else { syncControls(); load(); }
  }

  function rangeSig() { return st.range === "custom" ? st.from + "-" + st.to : st.range; }

  /* Identity of the data in hand: the range, and whether the server sent GPU rows only. */
  function dataSig() { return rangeSig() + (C.GPU_ONLY_FILTERS.includes(st.gpus) ? "|gpu" : ""); }

  function reload(fresh) { st.limit = PAGE; st.glimit = GPAGE; render(); load(fresh); }

  function bindSeg(sel, fn) {
    $(sel).addEventListener("click", (e) => {
      const b = e.target.closest("button[data-v]");
      if (b) fn(b.dataset.v);
    });
  }

  function update(changes) {
    const before = dataSig();
    Object.assign(st, changes, { limit: PAGE, glimit: GPAGE });
    render();
    if (dataSig() !== before) load();        // GPU-only and all-rows data are fetched separately
  }

  bindSeg("#js-range", (v) => {
    if (v === "custom") {
      const [f, t] = bounds();
      st.showCustom = true;
      $("#js-from").value = localInput(f);
      $("#js-to").value = localInput(t);
      syncControls();
      return;
    }
    st.showCustom = false;
    st.range = v;
    reload();
  });
  $("#js-apply").addEventListener("click", () => {
    const f = new Date($("#js-from").value).getTime(), t = new Date($("#js-to").value).getTime();
    if (!f || !t) { setMsg("Pick both From and To.", "bad"); return; }
    st.from = Math.floor(f / 60000) * 60000; st.to = Math.floor(t / 60000) * 60000;
    st.range = "custom"; st.showCustom = false;
    reload();
  });
  $("#js-reload").addEventListener("click", () => reload(true));
  $("#js-reset").addEventListener("click", () => {
    const reRange = st.range !== DEF.range, before = dataSig();
    Object.assign(st, DEF, { open: new Set(), unfold: false, showCustom: false });
    if (reRange || dataSig() !== before) reload(); else update({});
  });
  bindSeg("#js-gpus", (v) => update({ gpus: v }));
  bindSeg("#js-mingh", (v) => update({ mingh: Number(v) }));
  bindSeg("#js-view", (v) => update({ view: v }));
  const groupBy = (by) => update({ by, open: new Set(), unfold: false });
  bindSeg("#js-by", groupBy);
  $("#js-mode").addEventListener("change", (e) => groupBy(e.target.value));
  $("#js-per").addEventListener("change", (e) => update({ per: e.target.checked, open: new Set(), unfold: false }));
  bindSeg("#js-size", (v) => update({ size: v }));
  bindSeg("#js-split", (v) => update({ split: v }));
  $("#js-preset").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-x]");
    if (b) update({ x: b.dataset.x, y: b.dataset.y });
  });
  for (const k of ["x", "y"]) {
    $("#js-" + k).replaceChildren(...C.SCATTER_AXES.map((a) => el("option", { value: a.key }, a.label)));
    $("#js-" + k).addEventListener("change", (e) => update({ [k]: e.target.value }));
  }
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (scatter && st.view === "scatter" && !$("#js-main").hidden) scatter.redraw();
      fitTable(true);
      if (cmpChart) cmpChart.redraw();
    }, 150);
  });

  let qTimer = null;
  $("#js-q").addEventListener("input", (e) => {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => update({ q: e.target.value }), 150);
  });
  $("#js-metric").replaceChildren(...C.FILTER_METRICS.map((m) => el("option", { value: m.key }, m.label)));
  $("#js-metric").addEventListener("change", (e) => update({ metric: e.target.value }));
  for (const id of ["below", "above"]) {
    $("#js-" + id).addEventListener("input", (e) => update({ [id]: num(e.target.value.trim()) }));
  }
  $("#js-tokens").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tok]");
    if (!b) return;
    const tok = b.dataset.tok;
    const parts = st.q.split(/\s+/).filter(Boolean);
    const q = parts.includes(tok) ? parts.filter((x) => x !== tok).join(" ") : parts.concat(tok).join(" ");
    update({ q });
  });
  $("#js-more").addEventListener("click", () => {
    if (st.view === "groups") st.glimit += GPAGE; else st.limit += PAGE;
    render();
  });
  $("#js-jobs").tHead.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-k]");
    if (!b) return;
    const k = b.dataset.k;
    const textual = ["user", "name", "state", "nodes", "summary_state"].includes(k);
    update(st.sort === k ? { dir: st.dir === "asc" ? "desc" : "asc" } : { sort: k, dir: textual ? "asc" : "desc" });
    const nb = document.querySelector('#js-jobs button[data-k="' + k + '"]');
    if (nb) nb.focus();
  });
  $("#js-groups").tHead.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-g]");
    if (!b) return;
    const k = b.dataset.g;
    update(st.gsort === k ? { gdir: st.gdir === "asc" ? "desc" : "asc" } : { gsort: k, gdir: ["key", "users"].includes(k) ? "asc" : "desc" });
    const nb = document.querySelector('#js-groups button[data-g="' + k + '"]');
    if (nb) nb.focus();
  });

  function toggleGroup(tr) {
    const k = tr.dataset.key;
    if (st.open.has(k)) st.open.delete(k); else st.open.add(k);
    render();
    const again = [...document.querySelectorAll("#js-groups tr.js-grow-row")].find((x) => x.dataset.key === k);
    if (again) again.focus();
  }
  $("#js-groups").tBodies[0].addEventListener("click", (e) => {
    if (e.target.closest("a")) return;
    const tr = e.target.closest("tr.js-grow-row");
    if (tr) toggleGroup(tr);
  });
  $("#js-groups").tBodies[0].addEventListener("keydown", (e) => {
    const tr = e.target.closest("tr.js-grow-row");
    if (tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); toggleGroup(tr); }
  });

  document.addEventListener("change", (e) => {
    if (!e.target.matches("input[data-pick]")) return;
    const r = rowByKey(e.target.dataset.pick);
    if (r) setPicks(C.compareToggle(picks, r));
  });
  $("#js-cmp-clear").addEventListener("click", () => setPicks([]));
  $("#js-cmp-go").addEventListener("click", () => {
    if (picks.length < 2) return;
    history.pushState(cameFrom(), "", location.pathname + C.compareSearch(picks, "auto", "avg"));
    window.scrollTo(0, 0);
    showCompare(C.parseCompare(location.search), true);
  });
  setPicks([]);

  // Job links open the job view in place; the explorer state stays in the history entry behind it.
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-job]");
    if (!a || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    history.pushState(cameFrom(), "", a.getAttribute("href"));
    window.scrollTo(0, 0);
    route();
  });
  window.addEventListener("popstate", route);

  route();
})();
