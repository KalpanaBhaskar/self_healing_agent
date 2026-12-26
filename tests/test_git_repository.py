import base64
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adapters.git_repository import Repository, RepositoryError


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo_path = root
        self.git("init", "-q", "-b", "main")
        for v in ("first","second"):
            (root / "source.py").write_text(v + "\n")
            (root / ".env").write_text("ignored")
            self.git("add", "-f", "source.py", ".env")
            self.git("-c","user.name=Test","-c","user.email=test@example.org",
                     "commit","--no-gpg-sign","-qm",v)
        self.repo = Repository("local",root=root,branch="main")

    def git(self, *args):
        return subprocess.check_output(["git",*args], cwd=self.repo_path)

    def test_only_committed_files(self):
        (self.repo_path / "source.py").write_text("uncommitted")
        before = self.git("status","--porcelain")
        new, old = self.repo.history()
        self.assertEqual(list(self.repo.files(old)), ["source.py"])
        self.assertEqual(self.repo.changed_files(old,new),["source.py"])
        self.assertIn("+second",self.repo.diff(old,new,"source.py"))
        self.assertEqual(self.repo.read(new,"source.py"),"second\n")
        self.assertEqual(before, self.git("status","--porcelain"))

    def test_boundaries(self):
        for bad in ("HEAD","--help","main:source.py","../main"):
            with self.assertRaises(ValueError):
                self.repo.files(bad)
        for bad in ("../source.py","/source.py","C:\\source.py",".env","secrets.yml","credentials.py"):
            with self.assertRaises(PermissionError):
                self.repo.read("a"*40,bad)
        with self.assertRaises(ValueError):
            self.repo.history(1000)

    def test_remote_blob_not_symlinks(self):
        repo = Repository("github")
        sha = "a"*40
        tree = {"tree":[{"mode":"120000","path":"link.py","sha":sha},
                        {"mode":"100644","path":"code.py","sha":sha}]}
        blob = {"encoding":"base64","size":2,"content":base64.b64encode(b"ok").decode()}
        with patch.object(repo,"_get",side_effect=[tree,tree,blob]):
            with self.assertRaises(FileNotFoundError):
                repo.read(sha,"link.py")
            self.assertEqual(repo.read(sha,"code.py"),"ok")
        with patch.object(repo,"_get",return_value={"truncated":True}):
            with self.assertRaises(RepositoryError):
                repo.files(sha)

    def test_large_file(self):
        (self.repo_path / "source.py").write_bytes(b"a"*131073)
        self.git("-c","user.name=Test","-c","user.email=test@example.org",
                 "commit","--no-gpg-sign","-qam","large")
        with self.assertRaises(RepositoryError):
            self.repo.read(self.repo.history()[0],"source.py")
