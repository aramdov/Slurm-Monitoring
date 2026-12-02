/* Small footer naming the deployed build (branch @ commit). The launcher sets SLURM_DASHBOARD_BUILD;
   when it is unset /api/build answers null and nothing is drawn. */
(function () {
  fetch("api/build").then((r) => (r.ok ? r.json() : null)).then((d) => {
    if (!d || !d.build) return;
    const el = document.createElement("footer");
    el.className = "build-stamp";
    el.textContent = "build: " + d.build;
    el.style.cssText = "font:11px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;opacity:.6;" +
      "padding:12px 16px;text-align:right;";
    document.body.appendChild(el);
  }).catch(() => {});
})();
