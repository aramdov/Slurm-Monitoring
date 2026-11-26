"""Waiting-view rules come from env on clusters other than BCM11 (deploy/firebird/run.sh).

Each case imports config in a fresh interpreter, since the values are read at import.
"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ('SLURM_DASHBOARD_WAITING_QOS_GPU_CAPS', 'SLURM_DASHBOARD_WAITING_DEFAULT_GPU_CAP',
        'SLURM_DASHBOARD_WAITING_EXCLUDED_PARTITIONS')
PROBE = """
import json, config
h = config.waiting_cap_history()
print(json.dumps({'history': h, 'caps': config.WAITING_QOS_GPU_CAPS,
                  'default': config.WAITING_DEFAULT_GPU_CAP,
                  'excluded': list(config.WAITING_EXCLUDED_PARTITIONS)}))
"""


def probe(**env_values):
    env = {k: v for k, v in os.environ.items() if k not in KEYS}
    env.update(env_values)
    out = subprocess.run([sys.executable, '-c', PROBE], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class WaitingConfigTest(unittest.TestCase):
    def test_defaults_are_bcm11(self):
        got = probe()
        self.assertEqual(got['excluded'], ['rtx'])
        self.assertEqual(got['default'], 35)
        self.assertEqual(len(got['history']), 2)
        self.assertEqual(got['caps']['researcher'], 14)

    def test_firebird_env_means_no_cap_and_no_excluded_partition(self):
        got = probe(SLURM_DASHBOARD_WAITING_QOS_GPU_CAPS='{"normal": null, "gpu16": null}',
                    SLURM_DASHBOARD_WAITING_DEFAULT_GPU_CAP='null',
                    SLURM_DASHBOARD_WAITING_EXCLUDED_PARTITIONS='[]')
        self.assertEqual(got['history'], [{'from_ms': None, 'caps': {'normal': None, 'gpu16': None},
                                           'default_cap': None}])
        self.assertEqual(got['caps'], {'normal': None, 'gpu16': None})
        self.assertIsNone(got['default'])
        self.assertEqual(got['excluded'], [])

    def test_empty_values_keep_defaults(self):
        got = probe(SLURM_DASHBOARD_WAITING_DEFAULT_GPU_CAP='',
                    SLURM_DASHBOARD_WAITING_EXCLUDED_PARTITIONS=' ')
        self.assertEqual((got['default'], got['excluded']), (35, ['rtx']))


if __name__ == '__main__':
    unittest.main()
