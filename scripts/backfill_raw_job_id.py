"""Fill jobs.raw_job_id from sacct JobIDRaw for rows recorded before the column existed.

Prometheus labels GPU series with the raw id, so an array task such as 8962_84 (raw 9143)
has no GPU trend until its row carries it. Dry run by default; --apply writes.
Only rows with raw_job_id NULL change, and only when sacct knows the job id with one raw id
and one of its records has the row's submit time.

    python scripts/backfill_raw_job_id.py --db data/slurm_history.db [--apply]
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
import re
import sqlite3
import subprocess
import time

JOB_ID = re.compile(r'\d+(?:_\d+)?')


def parse_sacct(output):
    """'JobID|JobIDRaw|Submit' lines (Submit in UTC) -> {job_id: (raws, submits_ms)}."""
    known = defaultdict(lambda: (set(), set()))
    for line in output.splitlines():
        parts = [p.strip() for p in line.split('|')]
        if len(parts) != 3 or not JOB_ID.fullmatch(parts[0]) or not parts[1].isdigit():
            continue
        try:
            submit = int(datetime.fromisoformat(parts[2]).replace(tzinfo=timezone.utc).timestamp()) * 1000
        except ValueError:
            continue
        known[parts[0]][0].add(parts[1])
        known[parts[0]][1].add(submit)
    return dict(known)


def plan(rows, known):
    """rows: [(job_id, submit_ms)] with raw_job_id NULL -> ([(raw, job_id, submit_ms)], stats)."""
    updates, stats = [], Counter()
    for job_id, submit in rows:
        if not JOB_ID.fullmatch(job_id or ''):
            stats['not_a_single_job'] += 1
        elif job_id not in known:
            stats['not_in_sacct'] += 1
        elif len(known[job_id][0]) != 1:
            stats['several_raw_ids'] += 1
        elif submit not in known[job_id][1]:
            stats['submit_mismatch'] += 1
        else:
            updates.append((next(iter(known[job_id][0])), job_id, submit))
            stats['array_task' if '_' in job_id else 'plain_job'] += 1
    return updates, stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default='data/slurm_history.db')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with sqlite3.connect('file:' + args.db + '?mode=ro', uri=True) as c:
        rows = c.execute('SELECT job_id, submit_time_ms FROM jobs WHERE raw_job_id IS NULL').fetchall()
    first = min((s for _, s in rows if s), default=None)
    if first is None:
        print(json.dumps({'null_rows': len(rows)}))
        return
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
    command = ['sacct', '-a', '-X', '-D', '-n', '-P', '-S', iso(first - 86_400_000),
               '-E', iso(int(time.time() * 1000)), '--format=JobID%100,JobIDRaw,Submit']
    output = subprocess.run(command, env=dict(os.environ, TZ='UTC', SLURM_TIME_FORMAT='standard'),
                            capture_output=True, text=True, check=True, timeout=300).stdout
    updates, stats = plan(rows, parse_sacct(output))
    written = 0
    if args.apply and updates:
        with sqlite3.connect(args.db, timeout=30) as c:
            for raw, job_id, submit in updates:
                written += c.execute('UPDATE jobs SET raw_job_id = ? WHERE job_id = ? AND submit_time_ms = ?'
                                     ' AND raw_job_id IS NULL', (raw, job_id, submit)).rowcount
    print(json.dumps({'null_rows': len(rows), **stats, 'apply': args.apply, 'written': written}))


if __name__ == '__main__':
    main()
