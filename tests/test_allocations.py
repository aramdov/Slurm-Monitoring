import tempfile, unittest, sqlite3, json,sys
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder if (folder/'history.py').exists() else folder.parent))
import history

class AllocationHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=self.tmp.name+'/h.db';history.init_db(self.db)
        self.job=dict(job_id='12_3',submit_time=1,start_time=1000,end_time=9000,
            state='RUNNING',req_gpus=1,req_cpus=8,
            allocations=[dict(node='b200-8b',gpus=1,cpus=8)])
        history.upsert_jobs(self.db,[self.job],2000)
    def tearDown(self):self.tmp.cleanup()
    def read(self):
        with sqlite3.connect(self.db) as c:
            return c.execute('select state,start_time_ms,allocations_json from jobs').fetchone()
    def test_completion_without_nodelist_retains_history(self):
        for tick,state in enumerate(('COMPLETING','COMPLETED')):
            history.upsert_jobs(self.db,[self.job|dict(state=state,allocations=[])],9000+tick)
            self.assertEqual(json.loads(self.read()[2]),self.job['allocations'])
        self.assertEqual(history.get_jobs_in_window(self.db,4000,5000)[0]['allocations'],self.job['allocations'])
    def test_terminal_missing_start_keeps_known_actual_start(self):
        history.upsert_jobs(self.db,[self.job|dict(state='FAILED',start_time=None,allocations=[])],9000)
        self.assertEqual(self.read()[1],1000)
        self.assertEqual(json.loads(self.read()[2]),self.job['allocations'])
    def test_pending_requeue_clears_old_assignment(self):
        history.upsert_jobs(self.db,[self.job|dict(state='PENDING',start_time=None,allocations=[])],9000)
        self.assertEqual(self.read()[1:],(None,'[]'))
    def test_changed_start_does_not_inherit_node(self):
        history.upsert_jobs(self.db,[self.job|dict(start_time=4000,allocations=[])],9000)
        self.assertEqual(json.loads(self.read()[2]),[])
    def test_nonempty_reassignment_is_authoritative(self):
        replacement=[dict(node='b200-8c',gpus=1,cpus=8)]
        history.upsert_jobs(self.db,[self.job|dict(allocations=replacement)],9000)
        self.assertEqual(json.loads(self.read()[2]),replacement)
    def test_repair_is_exact_idempotent_and_preserves_other_fields(self):
        history.upsert_jobs(self.db,[self.job|dict(state='COMPLETED')],9000)
        with sqlite3.connect(self.db) as c:c.execute("update jobs set allocations_json='[]'")
        evidence=self.job
        self.assertEqual(history.repair_missing_allocations(self.db,[evidence|dict(start_time=2)]),0)
        self.assertEqual(history.repair_missing_allocations(self.db,[evidence]),1)
        self.assertEqual(history.repair_missing_allocations(self.db,[evidence]),0)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute('select job_id,submit_time_ms,start_time_ms,end_time_ms,req_gpus,req_cpus from jobs').fetchone(),('12_3',1,1000,9000,1,8))
    def test_repair_conflict_is_atomic(self):
        with self.assertRaises(ValueError):
            history.repair_missing_allocations(self.db,[self.job,self.job|dict(allocations=[dict(node='x',gpus=1,cpus=8)])])
    def test_repair_never_changes_running_or_existing_assignments(self):
        self.assertEqual(history.repair_missing_allocations(self.db,[self.job]),0)

if __name__=='__main__':unittest.main()
