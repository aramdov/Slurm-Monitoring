import os
import unittest
from pathlib import Path

os.environ["SLURM_DASHBOARD_DISABLE_RECORDER"] = "1"

import app as dashboard_app
import config

STATIC = Path(__file__).resolve().parent.parent / "static"


class BuildStampTests(unittest.TestCase):
    def setUp(self):
        self._saved = config.BUILD
        self.client = dashboard_app.app.test_client()

    def tearDown(self):
        config.BUILD = self._saved

    def test_reports_the_launcher_build_string(self):
        config.BUILD = "bcm11-jobstats @ 188d48e"
        r = self.client.get("/api/build")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"build": "bcm11-jobstats @ 188d48e"})

    def test_unset_build_reports_null(self):
        config.BUILD = ""
        self.assertEqual(self.client.get("/api/build").get_json(), {"build": None})

    def test_every_page_loads_the_stamp_script(self):
        for page in ("index.html", "usage.html", "jobstats.html"):
            with self.subTest(page=page):
                self.assertIn('src="build-stamp.js', (STATIC / page).read_text())


if __name__ == "__main__":
    unittest.main()
