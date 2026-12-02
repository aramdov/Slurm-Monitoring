#!/usr/bin/env bash
# Firebird launcher: GPU telemetry from the jobstats Prometheus, no node sampler.
#
# Start (as root on vm-controller; runs as hrant, logs to journald):
#   systemd-run --unit=slurm-monitoring-dev --uid=hrant --gid=hrant \
#     -p WorkingDirectory=/srv/slurm-monitoring-dev/live -p UMask=0027 \
#     -p NoNewPrivileges=true -p PrivateTmp=true -p ProtectSystem=strict \
#     -p ReadWritePaths=/srv/slurm-monitoring-dev/live/data -p ProtectHome=read-only \
#     /srv/slurm-monitoring-dev/live/deploy/firebird/run.sh
# Stop:  systemctl stop slurm-monitoring-dev      Logs: journalctl -u slurm-monitoring-dev
# View from a laptop: ssh -N -L 19600:127.0.0.1:19600 hrant@46.70.194.14
#   then open http://127.0.0.1:19600/
set -euo pipefail
cd "$(dirname "$0")/../.."

# Prometheus is loopback-only on vm-controller (127.0.0.1:9090), exporters scraped every 30 s.
export SLURM_DASHBOARD_GPU_SOURCE=prometheus
export SLURM_DASHBOARD_PROMETHEUS_URL=http://127.0.0.1:9090
export SLURM_DASHBOARD_PROMETHEUS_SCRAPE_SEC=30
# Job QOS is "normal" and partition gpu's QOS gpu16 has had no per-user limit since
# 2026-10-26 14:29 (sacctmgr list transactions), so no cap holds a job back.
export SLURM_DASHBOARD_WAITING_QOS_GPU_CAPS='{"normal": null, "gpu16": null}'
export SLURM_DASHBOARD_WAITING_DEFAULT_GPU_CAP=none
# Partitions gpu and cpu only; job_submit.lua sends every GPU job to gpu.
export SLURM_DASHBOARD_WAITING_EXCLUDED_PARTITIONS='[]'
# Separate DB from the production instance in /srv/slurm-monitoring.
export SLURM_DASHBOARD_DB="$PWD/data/slurm_history.db"
# Set SLURM_DASHBOARD_DISABLE_RECORDER=1 in the unit to serve a frozen DB copy.
# No admin token and no SLURM_GPU_INGEST_TOKEN_FILE: admin edits and /api/gpu-samples answer 403/503.
export TZ=UTC PYTHONUNBUFFERED=1
# Page footer: which branch and commit this process serves ("-dirty" if tracked files differ).
if build=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" @ "$(git rev-parse --short HEAD 2>/dev/null); then
  git diff --quiet HEAD -- 2>/dev/null || build+="-dirty"
  export SLURM_DASHBOARD_BUILD="$build"
fi

# 19526 and :80 are the production dashboard.
exec /srv/slurm-monitoring/.venv/bin/gunicorn --no-control-socket --workers 1 --threads 4 \
  --timeout 120 --bind 127.0.0.1:19600 --access-logfile - --error-logfile - --capture-output app:app
