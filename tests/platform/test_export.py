import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from data_platform import export_run


class ExportTests(unittest.TestCase):
    def test_immutable_bundle_and_missing_metadata(self):
        rid = str(uuid4())
        run = dict(run_id=rid, partition_key="Chennai", finished_at="2026-12-23T13:00:00Z",
                   status="failed", task="process")
        with tempfile.TemporaryDirectory() as tmp, patch.object(export_run, "ROOT", Path(tmp)), \
                patch.object(export_run, "logs", return_value=[]):
            folder = export_run.export("lab", {"run": run.copy()})
            manifest = json.loads((folder / "manifest.json").read_text())
            self.assertIn("deployed_sha", manifest["missing"])
            self.assertIn("public weather fields", manifest["missing"])
            for name, checksum in manifest["sha256"].items():
                self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), checksum)
            with self.assertRaises(SystemExit):
                export_run.export("lab", {"run": run.copy()})

    def test_bad_id_rejected_before_query(self):
        with self.assertRaises(ValueError):
            export_run.select_run("lab", "../invalid")
