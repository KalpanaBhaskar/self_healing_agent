"""Task 1C tests. All history and source text here are synthetic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adapters.git_tools import git_evidence


class GitToolsTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        mount = patch("adapters.git_tools.DIRECTORY", self.root)
        mount.start()
        self.addCleanup(mount.stop)
        self.old, self.new = "a"*40, "b"*40
        self.row = dict(repository="org/repo",environment="lab", deployment_id="deployment",image_id="image",
                        baseline_run_id="healthy",baseline_verified=True,git_state="clean",
                        base_sha=self.old, deployed_sha=self.new, build_head=self.new)
        for sha, value in ((self.old,"before"),(self.new,"after")):
            data = dict(repository="org/repo", sha=sha, history=[sha],
                        files={"data_platform/code.py":f"def process():\n    return '{value}'\n",
                               "data_platform/compose.yaml":"setting: "+value})
            (self.root / (sha+".json")).write_text(json.dumps(data))

    def tool(self, name, **args):
        return git_evidence(name, args, self.row, "lab")[1]

    def test_source_comparison_and_scope(self):
        self.assertEqual(len(self.tool("get_changed_files")["files"]), 2)
        diff = self.tool("get_commit_diff")["diff"]
        self.assertIn("-    return 'before'", diff)
        self.assertIn("+    return 'after'", diff)
        self.assertEqual(self.tool("get_config_changes")["files"], ["data_platform/compose.yaml"])
        symbol = self.tool("find_symbol", symbol="process")["matches"][0]
        self.assertEqual(symbol["line"], 1)
        old = self.tool("get_file_content", path=symbol["path"], sha=self.old)
        self.assertIn("before", old["excerpt"])
        for path in ("data_platform/.env","../code.py","agent/llm.py"):
            with self.assertRaises(ValueError):
                self.tool("get_file_content",path=path)

    def test_untrusted_revision_or_baseline(self):
        with self.assertRaises(ValueError):
            self.tool("get_commit_diff", deployed_sha=self.old)
        self.row["baseline_verified"] = False
        self.assertIsNone(self.tool("get_deployed_version")["base_sha"])
        with self.assertRaises(ValueError):
            self.tool("get_commit_diff")
        self.row["git_state"] = "dirty"
        with self.assertRaises(ValueError):
            self.tool("get_recent_commits")

    def test_wrong_repository_or_missing_snapshot(self):
        self.row["repository"] = "wrong/repo"
        with self.assertRaises(ValueError):
            self.tool("get_recent_commits")
        self.row.update(build_head="c"*40,deployed_sha="c"*40)
        with self.assertRaises(ValueError):
            self.tool("get_recent_commits")

    def test_no_change_is_not_diff_proof(self):
        self.row["base_sha"] = self.new
        kind, payload = git_evidence("get_commit_diff",{},self.row,"lab")
        self.assertEqual(kind, "git_no_changes")
        self.assertFalse(payload["files"])
