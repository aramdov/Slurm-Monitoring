/* Scatter draws one dot per job with both selected metrics.
   jobstats-core.js supplies the axes, exclusions, colors, radius and hit lookup.
   Every string from the API reaches the page through textContent or setAttribute, never innerHTML. */
(function (root) {
  "use strict";
  const C = root.JobstatsCore;
  const ML = 40, MR = 12, MT = 10, MB = 34;   // plot frame inside the canvas, CSS px
  const ALPHA = 0.55;
  const RING = "#e4e4e7";
  const BUCKETS = [["1", "1 GPU"], ["2-7", "2–7 GPUs"], ["8+", "8+ GPUs"]];
  const REASON_LABELS = [
    ["not_started", "not started", false], ["cpu_only", "CPU-only", false], ["running", "running", true],
    ["no_summary", "no summary", true], ["low_sm", "SM under " + C.SCATTER_OCC_SM_MIN_SM + " % (occ/SM undefined)", true],
    ["no_value", null, true],
  ];
  // Drawn only for these pairs: [[x, y], label, note under the plot or null, either orientation?].
  // OCC <= SM always, so the SM/OCC line is a ceiling with SM on X and a floor with SM on Y.
  const OCC_NOTE = "Occupancy counts idle SM-cycles as zero, so it cannot exceed SM activity. " +
    "The distance %s the line is how empty the SMs were while active.";
  const DIAGONALS = [
    [["gpu_pct", "sm"], "SM = duty (reference)", null, true],
    [["sm", "occ"], "OCC = SM (ceiling)", OCC_NOTE.replace("%s", "below"), false],
    [["occ", "sm"], "SM = OCC (floor)", OCC_NOTE.replace("%s", "above"), false],
  ];
  // Preset pairs (same orientation as the buttons in jobstats.html) and their note under the plot.
  const PAIR_NOTES = [
    ["gpu_pct", "sm", "The gap between duty and SM is time when a kernel ran but most SMs sat empty."],
    ["sm", "tc", "Busy SMs with little tensor-core use. Expected for some codes, a lead for others."],
    ["sm", "dram", "Separates memory-bandwidth-heavy work from the rest of the low-tensor group."],
    ["sm", "occ_sm", "How full the SMs were while active. Low is normal for large matmul kernels, so read " +
      "it only for a job that already looks slow."],
  ];
  const NOTES = [
    "Duty and SM are measured separately (NVML and GPM) and averaged over the job's GPUs on their own, " +
      "so a job can sit above the line.",
    "GPU-h counts the whole job when it overlaps the range, even the part outside it.",
  ];

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function clamp(v) { return Math.min(100, Math.max(0, v)); }

  // Canvas axis text without the trailing "%": "GPU duty", "OCC/SM".
  const bare = (a) => a.axis.replace(/\s*%$/, "");

  function diagonal(xKey, yKey) {
    return DIAGONALS.find(([k, , , either]) => (k[0] === xKey && k[1] === yKey) ||
      (either && k[0] === yKey && k[1] === xKey)) || null;
  }

  function countLine(sp, ax, ay) {
    const noValue = "no " + (ax.key === ay.key ? bare(ax) : bare(ax) + " or " + bare(ay)) + " value";
    let t = "Plotted " + C.fmtNum(sp.plotted.jobs) + " jobs, " + C.fmtGpuHours(sp.plotted.gpu_hours) + " GPU-h.";
    const parts = [];
    for (const [k, fixed, withHours] of REASON_LABELS) {
      const b = sp.excluded[k];
      const label = fixed || noValue;
      if (!b.jobs) continue;
      parts.push(label + " " + C.fmtNum(b.jobs) + (withHours ? " (" + C.fmtGpuHours(b.gpu_hours) + " GPU-h)" : ""));
    }
    const out = sp.total_gpu_hours - sp.plotted.gpu_hours;
    if (sp.total_gpu_hours > 0 && out > 0) {
      t += " " + C.fmtNum(100 * out / sp.total_gpu_hours, 1) + " % of the selection's GPU-hours is not on the plot.";
    }
    const line = el("div", "js-sc-count");
    line.append(el("span", null, t));
    if (parts.length) {
      const details = el("details");
      details.append(el("summary", null, "Exclusions"), el("div", null, parts.join(", ") + "."));
      line.append(details);
    }
    return line;
  }

  function legendEl(colors) {
    const box = el("div", "js-sc-legend");
    for (const e of colors.legend) {
      const item = el("span", "js-sc-li");
      const sw = el("span", "js-sc-sw");
      sw.style.background = e.color;
      const label = el("span", "js-sc-key", (e.user == null ? "" : e.user + " · ") + e.label);
      label.title = label.textContent;
      item.append(sw, label, el("span", "js-dim", C.fmtGpuHours(e.gpu_hours) + " GPU-h"));
      box.append(item);
    }
    if (colors.other_groups) {
      const item = el("span", "js-sc-li");
      const sw = el("span", "js-sc-sw");
      sw.style.background = C.SCATTER_OTHER;
      item.append(sw, el("span", "js-sc-key", "other (" + C.fmtNum(colors.other_groups) + " groups)"));
      box.append(item);
    }
    const ring = el("span", "js-sc-li");
    ring.append(el("span", "js-sc-sw js-sc-sw-ring"), el("span", null, "ring: a GPU under 20 % duty"));
    const hollow = el("span", "js-sc-li");
    hollow.append(el("span", "js-sc-sw js-sc-sw-hollow"), el("span", null, "hollow: not every GPU reported"));
    box.append(ring, hollow);
    return box;
  }

  function tipLines(r, ax, ay) {
    const lines = [
      ["Job", r.jobid], ["Name", r.name], ["User", r.user || C.DASH], ["GPUs", C.fmtNum(r.alloc_gpus)],
      ["GPU-h", C.fmtGpuHours(r.gpu_hours)], ["Duty", C.fmtPct(r.gpu_pct)], ["SM", C.fmtPct(r.sm)],
    ];
    const extra = ax.key === ay.key ? [ax] : [ax, ay];
    for (const a of extra) {
      if (a.key === "gpu_pct" || a.key === "sm") continue;
      let v = C.fmtPct(C.scatterValue(r, a.key));
      if (a.key === "occ_sm") v += " (OCC " + C.fmtPct(r.occ) + " of SM " + C.fmtPct(r.sm) + ")";
      lines.push([bare(a), v]);
    }
    if (r.low_duty_gpus != null && r.summary_gpus) {
      lines.push(["Low-duty GPUs", r.low_duty_gpus + " of " + r.summary_gpus]);
    }
    const cov = r.coverage;
    if (cov) {
      // Duty and SM always; any other field the axes need only when it is below 1.
      const others = [];
      for (const f of new Set([...ax.needs, ...ay.needs])) {
        if (f !== "gpu_pct" && f !== "sm" && cov[f] != null && cov[f] < 1) others.push(f);
      }
      if ((cov.gpu_pct != null && cov.gpu_pct < 1) || (cov.sm != null && cov.sm < 1) || others.length) {
        const parts = ["duty " + C.fmtPct(100 * (cov.gpu_pct ?? 0), 0), "SM " + C.fmtPct(100 * (cov.sm ?? 0), 0)];
        for (const f of others) parts.push(bare(C.scatterAxis(f)) + " " + C.fmtPct(100 * cov[f], 0));
        lines.push(["Coverage", parts.join(", ")]);
      }
    }
    if (r.summary_gpus != null && r.summary_gpus < r.alloc_gpus) {
      lines.push(["Reported", r.summary_gpus + " of " + r.alloc_gpus + " GPUs"]);
    }
    return lines;
  }

  function render(container, rows, opts) {
    opts = opts || {};
    const ax = C.scatterAxis(opts.x) || C.scatterAxis("gpu_pct");
    const ay = C.scatterAxis(opts.y) || C.scatterAxis("sm");
    const diag = diagonal(ax.key, ay.key);
    const sp = C.scatterSplit(rows, ax.key, ay.key);
    const colors = C.scatterColors(sp.points, opts.mode, opts.perUser);
    let maxH = 0;
    for (const r of sp.points) if ((r.gpu_hours || 0) > maxH) maxH = r.gpu_hours;

    const tip = el("div", "js-sc-tip");
    tip.hidden = true;
    tip.setAttribute("role", "tooltip");
    const plots = el("div", "js-sc-plots");
    const notes = el("div", "js-sc-notes");
    const preset = PAIR_NOTES.find(([x, y]) => x === ax.key && y === ay.key);
    const pn = preset ? preset[2] : diag?.[2];
    // The duty/SM note talks about "the line", so it shows only where that line is drawn.
    const dutyLine = diag === DIAGONALS[0];
    for (const n of [pn, dutyLine ? NOTES[0] : null, NOTES[1]]) if (n) notes.append(el("p", "js-hint", n));
    const layoutBox = el("div", "js-sc-layout");
    layoutBox.append(plots, legendEl(colors));
    container.replaceChildren(countLine(sp, ax, ay), layoutBox, notes, tip);

    const panels = [];
    if (!sp.points.length) {
      plots.append(el("div", "js-sc-empty", "No jobs to plot"));
    } else if (opts.split) {
      plots.classList.add("js-sc-split");
      for (const [b, label] of BUCKETS) {
        const pts = sp.points.filter((r) => C.scatterBucket(r.alloc_gpus) === b);
        let h = 0;
        for (const r of pts) h += r.gpu_hours || 0;
        panels.push(makePanel(label, pts, C.fmtNum(pts.length) + " jobs, " + C.fmtGpuHours(h) + " GPU-h"));
      }
    } else {
      panels.push(makePanel(null, sp.points, null));
    }
    for (const p of panels) plots.append(p.box);

    function makePanel(label, pts, sub) {
      const box = el("div", "js-sc-panel");
      if (label) {
        const head = el("div", "js-sc-head");
        head.append(el("span", "js-sc-title", label), el("span", "js-dim", sub));
        box.append(head);
      }
      const canvas = el("canvas", "js-sc-canvas");
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", "Scatter of " + pts.length + " jobs: " + ax.axis + " against " + ay.axis);
      box.append(canvas);
      const p = { box, canvas, pts, dots: [], index: null, hl: null, w: 0, h: 0 };
      bind(p);
      return p;
    }

    function layout(p) {
      const w = Math.max(160, Math.round(p.canvas.getBoundingClientRect().width || 0) || 600);
      const h = Math.max(200, Math.min(440, Math.round(w * 0.72)));
      const dpr = root.devicePixelRatio || 1;
      p.canvas.width = Math.round(w * dpr);
      p.canvas.height = Math.round(h * dpr);
      p.canvas.style.height = h + "px";
      p.w = w;
      p.h = h;
      const pw = w - ML - MR, ph = h - MT - MB;
      p.sx = (v) => ML + clamp(v) / 100 * pw;
      p.sy = (v) => MT + (1 - clamp(v) / 100) * ph;
      p.dots = p.pts.map((r) => ({ x: p.sx(C.scatterValue(r, ax.key)), y: p.sy(C.scatterValue(r, ay.key)),
                                   r: C.scatterRadius(r.gpu_hours, maxH, opts.size), row: r,
                                   color: colors.colorOf(r), marks: C.scatterMarks(r, ax.key, ay.key) }))
        .map((d, i) => [d, i]).sort((a, b) => b[0].r - a[0].r || a[1] - b[1]).map((x) => x[0]);
      p.index = C.scatterIndex(p.dots);
      p.hl = null;
      p.base = null;
      return dpr;
    }

    function draw(p, dpr) {
      const ctx = p.canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, p.w, p.h);
      const x0 = p.sx(0), x1 = p.sx(100), y0 = p.sy(0), y1 = p.sy(100);
      ctx.lineWidth = 1;
      ctx.font = "10px ui-monospace, monospace";
      ctx.fillStyle = "#a1a1aa";
      for (let v = 0; v <= 100; v += 20) {
        ctx.strokeStyle = v === 0 ? "#52525b" : "#27272a";
        ctx.beginPath(); ctx.moveTo(p.sx(v), y0); ctx.lineTo(p.sx(v), y1); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(x0, p.sy(v)); ctx.lineTo(x1, p.sy(v)); ctx.stroke();
        ctx.textAlign = "center"; ctx.textBaseline = "top";
        ctx.fillText(String(v), p.sx(v), y0 + 4);
        ctx.textAlign = "right"; ctx.textBaseline = "middle";
        ctx.fillText(String(v), x0 - 5, p.sy(v));
      }
      ctx.textAlign = "center"; ctx.textBaseline = "bottom";
      ctx.fillText(ax.axis, (x0 + x1) / 2, p.h - 1);
      ctx.save();
      ctx.translate(10, (y0 + y1) / 2); ctx.rotate(-Math.PI / 2);
      ctx.textBaseline = "middle"; ctx.fillText(ay.axis, 0, 0);
      ctx.restore();
      if (diag) {
        ctx.setLineDash([5, 4]); ctx.strokeStyle = "#71717a";
        ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
        ctx.setLineDash([]);
        ctx.textAlign = "right"; ctx.textBaseline = "top";
        ctx.fillText(diag[1], x1 - 4, y1 + 4);
      }

      for (const d of p.dots) {
        const color = d.color, m = d.marks;
        ctx.beginPath();
        ctx.arc(d.x, d.y, d.r, 0, 2 * Math.PI);
        if (m.hollow) {
          ctx.globalAlpha = 1; ctx.lineWidth = 1.25; ctx.strokeStyle = color; ctx.stroke();
        } else {
          ctx.globalAlpha = ALPHA; ctx.fillStyle = color; ctx.fill();
        }
        ctx.globalAlpha = 1;
        if (m.ring) { ctx.lineWidth = 1.5; ctx.strokeStyle = RING; ctx.stroke(); }
      }
      try { p.base = ctx.getImageData(0, 0, p.canvas.width, p.canvas.height) || null; } catch (e) { p.base = null; }
      drawHighlight(p, ctx);
    }

    function drawHighlight(p, ctx) {
      if (!p.hl) return;
      ctx.beginPath();
      ctx.arc(p.hl.x, p.hl.y, p.hl.r + 2.5, 0, 2 * Math.PI);
      ctx.lineWidth = 2; ctx.strokeStyle = "#fafafa"; ctx.stroke();
    }

    // Hover: restore the saved base drawing and add the ring, instead of redrawing every dot.
    function rehighlight(p) {
      const ctx = p.canvas.getContext("2d");
      if (!ctx || !p.base) { draw(p, root.devicePixelRatio || 1); return; }
      const dpr = p.canvas.width / p.w;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.putImageData(p.base, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawHighlight(p, ctx);
    }

    function showTip(d, cx, cy) {
      if (!d) { tip.hidden = true; return; }
      tip.replaceChildren(...tipLines(d.row, ax, ay).map(([k, v]) => {
        const line = el("div");
        line.append(el("span", "js-dim", k + " "), el("b", null, String(v)));
        return line;
      }));
      tip.hidden = false;
      const host = container.getBoundingClientRect ? container.getBoundingClientRect() : { left: 0, top: 0, width: 0 };
      const left = cx - host.left + 14;
      tip.style.left = Math.max(0, Math.min(left, (host.width || left + 240) - (tip.offsetWidth || 240))) + "px";
      tip.style.top = (cy - host.top + 14) + "px";
    }

    function hitAt(p, e) {
      // Dots live in the layout's CSS-px space; the canvas may be shown at another size since then.
      const rect = p.canvas.getBoundingClientRect();
      const kx = rect.width > 0 ? p.w / rect.width : 1, ky = rect.height > 0 ? p.h / rect.height : 1;
      return C.scatterHit(p.index, (e.clientX - rect.left) * kx, (e.clientY - rect.top) * ky);
    }

    function bind(p) {
      let pending = null;
      p.canvas.addEventListener("pointermove", (e) => {
        const ev = { clientX: e.clientX, clientY: e.clientY };
        if (pending) { pending = ev; return; }
        pending = ev;
        const raf = root.requestAnimationFrame || ((f) => setTimeout(f, 16));
        raf(() => {
          const last = pending;
          pending = null;
          if (!p.index) return;
          const d = hitAt(p, last);
          if (d !== p.hl) {
            p.hl = d;
            rehighlight(p);
            p.canvas.style.cursor = d ? "pointer" : "";
          }
          showTip(d, last.clientX, last.clientY);
        });
      });
      p.canvas.addEventListener("pointerleave", () => {
        if (p.hl) { p.hl = null; rehighlight(p); }
        tip.hidden = true;
      });
      p.canvas.addEventListener("click", (e) => {
        if (!p.index) return;
        const d = hitAt(p, e);
        if (d && opts.onOpen) opts.onOpen(d.row, !!(e.ctrlKey || e.metaKey));
      });
    }

    function redraw() {
      tip.hidden = true;
      for (const p of panels) draw(p, layout(p));
    }

    redraw();
    return { redraw };
  }

  root.JobstatsScatter = { render };
})(typeof self !== "undefined" ? self : this);
