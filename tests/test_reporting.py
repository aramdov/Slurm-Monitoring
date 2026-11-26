import json, sqlite3, tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'slurm-monitoring'))
sys.path.insert(0, str(Path(__file__).parent))
import history
M=60_000

class ReportingTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=self.tmp.name+'/test.db'
        history.init_db(self.db)
        history.update_meta(self.db,['n'],{'n':'IDLE'},{},8,128,0,{}, {'n':{'gpus':8,'cpus':128}})
    def tearDown(self):self.tmp.cleanup()
    def job(self,submit,start,end):
        history.upsert_jobs(self.db,[dict(job_id='1',submit_time=submit,start_time=start,
            end_time=end,state='REQUEUED',user='a',req_gpus=8,req_cpus=128,
            allocations=[dict(node='n',gpus=8,cpus=128)])],end)
    def report(self,t,grace=45_000):
        with sqlite3.connect(self.db) as c:
            history._record_reporting(c,'n',t,{'gpus':8,'cpus':128},grace)
    def test_gap_zero_and_requeued_attempts_preserved(self):
        self.job(0,0,30*M); self.job(20*M,20*M,30*M)
        for t in range(0,5*M,15_000):self.report(t)
        for t in range(20*M,25*M,15_000):self.report(t)
        d=history.get_usage_buckets(self.db,0,30*M)
        self.assertEqual(d['users']['a'],[4.4,0,4.4])
        self.assertEqual(d['capacity_buckets']['available_gpus'],[4.4,0,4.4])
        self.assertEqual(d['capacity_buckets']['gpus'],[8,8,8])
        self.assertAlmostEqual(d['available_gpus_hours'],8*11/60)
        grouped=history.get_usage_buckets(self.db,0,30*M,'project')
        self.assertEqual(grouped['users']['Unassigned'],d['users']['a'])
    def test_idle_authenticated_post_counts_without_job_metrics(self):
        history.ingest_gpu_sample(self.db,dict(node='n',timestamp_ms=M,jobs=[]),M)
        d=history.get_usage_buckets(self.db,M,2*M)
        self.assertEqual(d['capacity_buckets']['available_gpus'],[6])
        self.assertEqual(d['users'],{})
    def test_backfill_retains_downtime_after_disk_retention(self):
        self.job(0,0,30*M)
        for t in list(range(0,5*M,15_000))+list(range(20*M,25*M,15_000)):
            history.insert_disk_sample(self.db,[{'mount':'/'}],t)
        history.backfill_reporting(self.db)
        with sqlite3.connect(self.db) as c:c.execute('DELETE FROM disk_samples')
        d=history.get_usage_buckets(self.db,0,30*M)
        self.assertEqual(d['users']['a'][1],0)
        self.assertEqual(d['capacity_buckets']['available_gpus'][1],0)
        history.backfill_reporting(self.db)
        self.assertEqual(d,history.get_usage_buckets(self.db,0,30*M))
    def test_grace_change_does_not_double_count(self):
        self.report(0,90_000);self.report(15_000)
        d=history.get_usage_buckets(self.db,0,M)
        self.assertEqual(d['capacity_buckets']['available_gpus'],[8])
    def test_simultaneous_other_jobs_still_count(self):
        self.report(0)
        self.job(0,0,M)
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO jobs(job_id,user,start_time_ms,end_time_ms,submit_time_ms,req_gpus,req_cpus,allocations_json,last_seen_ms) VALUES('2','a',0,60000,1,8,128,?,60000)",(json.dumps([dict(node='n',gpus=8,cpus=128)]),))
        self.assertEqual(history.get_usage_buckets(self.db,0,M)['users']['a'],[12])
    def test_unknown_earlier_history_not_filled_as_zero(self):
        self.report(10*M)
        d=history.get_usage_buckets(self.db,0,20*M)
        self.assertIsNone(d['capacity_buckets']['available_gpus'][0])
        self.assertFalse(d['reporting_coverage_complete'])

if __name__=='__main__':unittest.main()
