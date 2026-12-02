import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
import backfill_raw_job_id as b  # noqa: E402

T = 1795692567000
SACCT = '\n'.join([
    '8962_83|9142|2026-11-26T11:29:27',
    '8962_84|9143|2026-11-26T11:29:27',
    '9146|9146|2026-11-26T19:54:27',
    '7000|7000|2026-11-26T10:00:00',      # requeued: two records, same raw id
    '7000|7000|2026-11-26T11:00:00',
    '7100_1|7101|2026-11-26T10:00:00',    # impossible in practice: two raw ids
    '7100_1|7999|2026-11-26T10:00:00',
    '8962_[87-140]|8962|2026-11-26T11:29:27',
    'garbage line',
    '7200|7200|Unknown',
])


class BackfillRawJobIdTest(unittest.TestCase):
    def setUp(self):
        self.known = b.parse_sacct(SACCT)

    def test_parse(self):
        self.assertEqual(self.known['8962_84'], ({'9143'}, {T}))
        self.assertEqual(len(self.known['7000'][1]), 2)
        self.assertNotIn('8962_[87-140]', self.known)
        self.assertNotIn('7200', self.known)

    def test_plan(self):
        rows = [('8962_84', T), ('9146', 1795722867000), ('7000', 1795687200000),
                ('8962_83', T + 1000), ('7100_1', 1795687200000), ('1194_[4-15]', T), ('5', T)]
        updates, stats = b.plan(rows, self.known)
        self.assertEqual(updates, [('9143', '8962_84', T), ('9146', '9146', 1795722867000),
                                   ('7000', '7000', 1795687200000)])
        self.assertEqual(dict(stats), {'array_task': 1, 'plain_job': 2, 'submit_mismatch': 1,
                                       'several_raw_ids': 1, 'not_a_single_job': 1, 'not_in_sacct': 1})


if __name__ == '__main__':
    unittest.main()
