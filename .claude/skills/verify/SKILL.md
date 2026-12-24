---
name: verify
description: Verify a change to the Slurm-Monitoring dashboard end to end on bcm11-headnode - all tests, then a private copy of the app on live data with headless Chromium screenshots. Use after editing app.py, history.py, jobstats_web.py, any static/ file or a test, before saying a dashboard change works, before committing it, and when Aram reports something looks cut off, broken or empty.
---

# Verify the dashboard

Run from the repo root on bcm11-headnode:

```bash
scripts/verify.sh                                  # tests + / /usage /jobstats at two widths
scripts/verify.sh --tests-only                     # while iterating on logic
scripts/verify.sh '/jobstats?<query>'              # one page state
```

Then **Read every PNG it lists that your change could affect**. A passing script only means no
exceptions, failed requests or failing tests. It cannot see wrong numbers or bad layout.

## What to look for in the PNGs

- The thing you changed is visible and does what was asked.
- No text overlapping or cut off, no empty chart where data should be, no column of dashes that had values before.
- One number on the page agrees with its source (`squeue`, `sacct` or the `/api/...` response).

To test an interaction, the page needs a running server. Start the private copy yourself with the same
environment as `scripts/verify.sh`, then use `~/scripts/webshot URL --click SELECTOR`.

## Rules

- Never point a test run at ports 19526 (Hrant's production dashboard) or 19527 (`slurm-dashboard-aram`), and
  never at the live `data/slurm_history.db`. The app starts a recorder on import that writes to its database.
- `config.py` defaults to `0.0.0.0:19526`, so do not run `python app.py` bare.
- Restarting `slurm-dashboard-aram` to deploy Python changes needs Aram's yes. It serves `static/` from this
  checkout, so a saved change there is live on 19527 at the next page load. Try risky ones in an export first.
- Report failures that were there before your change separately. To check, export the previous commit and run the
  script there. Do not stash.

  ```bash
  D=$(mktemp -d /mnt/weka/adovlatyan/tools/headless-chromium/tmp/base-XXXX)
  git archive HEAD | tar -x -C "$D" && cp scripts/verify.sh "$D/scripts/" && "$D/scripts/verify.sh"
  ```

## Known

- `webshot` cannot see content cropped by `overflow: hidden` (`.usage-layout`). After a layout change, Read a 768 and a 390 px PNG too.
- `npm test` by itself fails here: it needs `NODE_PATH=/mnt/weka/adovlatyan/tools/node/node_modules` and `TZ=UTC`.
