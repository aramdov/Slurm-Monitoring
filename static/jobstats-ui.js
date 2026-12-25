/* Explorer drawers, column choices and the controls that mirror hidden filters. */
(function () {
  "use strict";
  const C = window.JobstatsCore;
  const $ = (s) => document.querySelector(s);
  const storageKey = (view) => "jobstats.columns." + view;
  const defaults = (cols) => new Set(cols.filter((c) => c.def).map((c) => c.k));

  function read(view, cols) {
    try {
      const keys = JSON.parse(window.localStorage.getItem(storageKey(view)));
      if (Array.isArray(keys) && keys.every((k) => typeof k === "string")) {
        const known = new Set(cols.filter((c) => keys.includes(c.k)).map((c) => c.k));
        if (!keys.length || known.size) return known;
      }
    } catch (_) { /* Storage can be blocked or contain invalid JSON. */ }
    return defaults(cols);
  }

  function create(el, st, tables, update, resetSort) {
    const chosen = {};
    for (const [view, cols] of Object.entries(tables)) chosen[view] = read(view, cols);
    const sort = () => st.view === "jobs" ? st.sort : st.gsort;
    const available = () => tables[st.view].filter((c) => c.k !== "pick" || (st.data && st.data.timeseries));
    // A shared link can temporarily reveal a column without changing the saved choice.
    const visible = (c) => c.fixed || c.k === sort() || chosen[st.view].has(c.k);
    const columns = () => available().filter(visible);

    function save() {
      try {
        window.localStorage.setItem(storageKey(st.view), JSON.stringify([...chosen[st.view]]));
      } catch (_) { /* Keep changes for this page even when writes fail. */ }
    }

    function choices() {
      $("#js-choices").replaceChildren(...available().map((c) => {
        const locked = c.fixed || c.k === sort();
        const box = el("input", { type: "checkbox", value: c.k, disabled: locked });
        box.checked = visible(c);
        box.addEventListener("change", () => {
          if (box.checked) chosen[st.view].add(c.k); else chosen[st.view].delete(c.k);
          save();
          update({});
        });
        return el("label", null, box, c.h || "Compare", !c.fixed && locked ? " (sorted)" : "");
      }));
    }

    // A redraw can replace the Details opener while its dialog is open.
    for (const [panel, opener] of [["#js-filter-panel", "#js-filters"], ["#js-picker", "#js-columns"],
                                   ["#js-details", "#js-stats button"]]) {
      $(panel).addEventListener("close", () => $(opener)?.focus({ preventScroll: true }));
    }
    $("#js-columns").addEventListener("click", () => {
      choices();
      $("#js-picker").showModal();
    });
    $("#js-defaults").addEventListener("click", () => {
      chosen[st.view] = defaults(tables[st.view]);
      save();
      resetSort();
      choices();
    });
    $("#js-filters").addEventListener("click", () => $("#js-filter-panel").showModal());
    $("#js-reset").addEventListener("click", () => {
      const panel = $("#js-filter-panel");
      if (panel.open) panel.close();
    });

    const options = $(".js-options");
    document.addEventListener("pointerdown", (e) => {
      if (options.open && !options.contains(e.target)) options.open = false;
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !options.open) return;
      options.open = false;
      $(".js-options summary").focus({ preventScroll: true });
    });

    function sortMenu(view, selector) {
      const menu = $(selector);
      menu.replaceChildren(...tables[view].filter((c) => !c.nosort).flatMap((c) => [
        el("option", { value: c.k + ":desc" }, c.h + " ↓"),
        el("option", { value: c.k + ":asc" }, c.h + " ↑"),
      ]));
      menu.addEventListener("change", () => {
        const [key, dir] = menu.value.split(":");
        update(view === "jobs" ? { sort: key, dir } : { gsort: key, gdir: dir });
      });
      return menu;
    }

    const jobSort = sortMenu("jobs", "#js-job-sort");
    const groupSort = sortMenu("groups", "#js-group-sort");

    function sync() {
      $("#js-columns").hidden = st.view === "scatter";
      jobSort.hidden = st.view !== "jobs";
      groupSort.hidden = st.view !== "groups";
      jobSort.value = st.sort + ":" + st.dir;
      groupSort.value = st.gsort + ":" + st.gdir;
      // Removing the GPU filter can redraw the chips again when the request ends.
      const box = $("#js-active"), chips = [];
      const focused = [...box.children].indexOf(document.activeElement);
      const add = (label, change) => chips.push(el("button", { type: "button", class: "js-chip",
        "aria-label": "Remove " + label, onclick: (e) => { e.target.focus(); update(change); } }, label + " ×"));
      if (st.gpus !== "all") add(st.gpus === "0" ? "CPU only" : st.gpus + (st.gpus === "1" ? " GPU" : " GPUs"), { gpus: "all" });
      if (st.mingh) add("GPU-h ≥ " + st.mingh, { mingh: 0 });
      const label = C.FILTER_METRICS.find((m) => m.key === st.metric).label;
      if (st.below != null) add(label + " < " + st.below, { below: null });
      if (st.above != null) add(label + " ≥ " + st.above, { above: null });
      box.replaceChildren(...chips);
      if (focused >= 0) {
        const next = chips[focused] || chips[chips.length - 1] || $("#js-filters");
        next.focus({ preventScroll: true });
      }
    }

    function details(rows, agg) {
      const d = st.data, c = d.counts;
      const line = (label, value) => el("div", null, el("dt", null, label + " "), el("dd", null, value));
      $("#js-range-counts").replaceChildren(
        line(d.gpu_only ? "Loaded GPU jobs" : "Loaded jobs", C.fmtNum(d.jobs.length)),
        line("ok", C.fmtNum(c.ok)), line("under 60 s", C.fmtNum(c.short)), line("no data", C.fmtNum(c.none)), line("missing", C.fmtNum(c.missing)),
        line("invalid", C.fmtNum(c.invalid)), line("other", C.fmtNum(c.other)),
        ...(d.gpu_only ? [] : [line("never started", C.fmtNum(c.not_started))]),
        line("filtered out", C.fmtNum(d.jobs.length - rows.length)));
      $("#js-visible").replaceChildren(line("Started jobs", C.fmtNum(agg.jobs)),
        line("Never started (excluded)", C.fmtNum(rows.length - agg.jobs)),
        ...tables.jobs.filter((col) => col.tot && !["jobid", "name"].includes(col.k))
          .map((col) => line(col.h, col.tot(agg, rows))));
    }

    function summary(rows, agg, pct) {
      // Only Groups lacks a combined aggregate. Compute it on demand.
      const show = () => details(rows, agg || C.aggregate(rows));
      const panel = $("#js-details");
      if (panel.open) show();
      return el("button", { type: "button", "aria-haspopup": "dialog", title: "Share of GPU-hours summarized. Open Details",
        onclick: () => { show(); panel.showModal(); } }, pct + " summarized");
    }
    return { columns, sync, summary };
  }

  window.JobstatsUI = { create };
})();
