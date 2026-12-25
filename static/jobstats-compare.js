/* Compare page charts: one SM chart per job, stacked on shared axes, for /api/jobstats/compare.
   Pure helpers live in jobstats-core.js. Every string from the API reaches the page through
   textContent or setAttribute, never innerHTML. */
(function (root) {
  "use strict";
  const C = root.JobstatsCore;
  const NS = "http://www.w3.org/2000/svg";
  const H = 150, ML = 40, MR = 12, MT = 8, MB = 20;
  const PH = H - MT - MB;
  const Y = (v) => MT + PH - (Math.max(0, Math.min(v, 100)) / 100) * PH;

  function svg(tag, attrs) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
    return e;
  }

  function div(cls, text) {
    const e = document.createElement("div");
    e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // container: element to fill. body: the route's JSON. Returns {redraw} for a changed width.
  function render(container, body) {
    // A long job without samples must not squeeze the others into a corner.
    const drawn = body.jobs.filter((j) => j.points.length);
    const span = Math.max(1, ...(drawn.length ? drawn : body.jobs).map((j) => j.span_s));
    const axis = C.tsTimeAxis(span);
    const what = body.agg === "max" ? "mean of per-GPU peaks" : "mean across GPUs";
    let width = 0, charts = [];

    function card(job, i) {
      const box = div("js-ts-card js-cmp-card");
      const head = div("js-ts-head");
      const n = job.gpus_expected;
      head.append(div("js-ts-title", job.jobid + (job.row ? "  " + job.row.name : "")),
                  div("js-ts-unit", n > 1 ? n + " GPUs, " + what + ", band from lowest to highest GPU"
                    : n === 1 ? "1 GPU" + (body.agg === "max" ? ", peaks" : "") : ""));
      box.append(head);
      const notes = C.compareNotes(job, body.step_s);
      if (notes.length) box.append(div("js-cmp-notes", notes.join(" · ")));
      if (job.error || !job.points.length) {
        box.append(div("js-ts-empty js-cmp-empty", job.error || "No SM data for this job"));
        return box;
      }

      const pw = width - ML - MR;
      const x = (t) => ML + (Math.min(t, span) / span) * pw;
      const color = C.SCATTER_COLORS[i % C.SCATTER_COLORS.length];
      const s = svg("svg", { viewBox: "0 0 " + width + " " + H, class: "js-ts-svg", role: "img",
                             "aria-label": "SM activity over time, job " + job.jobid });
      const grid = svg("g", { class: "js-ts-gl" });
      const label = (txt, attrs) => {
        const e = svg("text", Object.assign({ class: "js-ts-tick" }, attrs));
        e.textContent = txt;
        grid.append(e);
      };
      for (const v of [0, 25, 50, 75, 100]) {
        grid.append(svg("line", { x1: ML, x2: ML + pw, y1: Y(v), y2: Y(v) }));
        if (v % 50 === 0) label(v + " %", { x: ML - 5, y: Y(v) + 3.5, "text-anchor": "end" });
      }
      for (const tv of axis.ticks) {
        if (tv * axis.div > span + 1e-6) continue;
        const xx = x(tv * axis.div);
        grid.append(svg("line", { x1: xx, x2: xx, y1: MT, y2: MT + PH }));
        label(tv + " " + axis.unit, { x: xx, y: H - 5, "text-anchor": xx > width - 40 ? "end" : "middle" });
      }
      s.append(grid);
      for (const [a, b] of C.compareMissing(job.points, n, body.step_s)) {
        s.append(svg("rect", { x: x(a), y: MT, width: Math.max(1, x(b) - x(a)), height: PH, class: "js-cmp-miss" }));
      }
      const at = (p, k) => x(p[0]).toFixed(1) + " " + Y(p[k]).toFixed(1);
      const segs = C.compareSegments(job.points, body.step_s);
      for (const seg of n > 1 ? segs : []) {
        s.append(svg("path", { d: "M" + seg.map((p) => at(p, 3)).join("L") + "L" +
          seg.slice().reverse().map((p) => at(p, 2)).join("L") + "Z", fill: color, class: "js-cmp-band" }));
      }
      const d = segs.map((seg) => "M" + seg.map((p) => at(p, 1)).join("L")).join("");
      s.append(svg("path", { d, stroke: color, class: "js-ts-line js-cmp-line" }));
      // where this job stops, when another one runs longer
      if (job.span_s < span) {
        s.append(svg("line", { x1: x(job.span_s), x2: x(job.span_s), y1: MT, y2: MT + PH, class: "js-cmp-end" }));
      }
      for (const [p] of segs.filter((seg) => seg.length === 1)) {   // a one-point path would not show
        s.append(svg("circle", { cx: x(p[0]).toFixed(1), cy: Y(p[1]).toFixed(1), r: 2.5, fill: color, class: "js-cmp-dot" }));
      }
      const cross = svg("line", { x1: 0, x2: 0, y1: MT, y2: MT + PH, class: "js-ts-cross", visibility: "hidden" });
      s.append(cross, svg("rect", { x: ML, y: MT, width: pw, height: PH, class: "js-ts-hit" }));
      const read = div("js-ts-read js-cmp-read", "\u00a0");
      box.append(s, read);
      charts.push({ job, svg: s, cross, read, x });
      return box;
    }

    function clear() {
      for (const c of charts) { c.cross.setAttribute("visibility", "hidden"); c.read.textContent = "\u00a0"; }
    }

    function hover(t) {
      for (const c of charts) {
        c.cross.setAttribute("x1", c.x(t).toFixed(1));
        c.cross.setAttribute("x2", c.x(t).toFixed(1));
        c.cross.setAttribute("visibility", "visible");
        c.read.textContent = C.compareReadout(c.job, t, body.step_s, axis);
      }
    }

    function draw() {
      width = Math.max(300, Math.round((container.clientWidth || 900) - 22));   // card padding and border
      charts = [];
      container.replaceChildren(...body.jobs.map(card));
      for (const c of charts) {
        let pending = null;
        const cancel = () => { if (pending) cancelAnimationFrame(pending); pending = null; };
        c.svg.addEventListener("pointermove", (e) => {
          const r = c.svg.getBoundingClientRect();
          const vx = r.width ? ((e.clientX - r.left) / r.width) * width : -1;
          cancel();
          if (vx < ML || vx > width - MR) { clear(); return; }
          pending = requestAnimationFrame(() => { pending = null; hover(((vx - ML) / (width - ML - MR)) * span); });
        });
        c.svg.addEventListener("pointerleave", () => { cancel(); clear(); });
      }
    }

    draw();
    return { redraw: draw };
  }

  root.JobstatsCompare = { render };
})(typeof self !== "undefined" ? self : this);
