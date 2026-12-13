"""Синхронизация данных через git (D-21, D-30): временные репозитории — «GitHub» (bare) и две машины."""
import asyncio
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from lh_nlm.commands import Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor

HAS_GIT = shutil.which("git") is not None


def sh(cwd, *args):
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def run(coro):
    return asyncio.run(coro)


@unittest.skipUnless(HAS_GIT, "git не установлен")
class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lh-sync-"))
        self.origin = self.tmp / "origin.git"
        sh(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.a = self.clone("laptop")
        self.b = self.clone("pc")
        self._old = os.environ.get("LH_DATA")
        self._feed = os.environ.get("LH_FEED_CMD")
        os.environ.pop("LH_FEED_CMD", None)
        self.fake = FakeExecutor()
        self.layer = Layer(lambda: self.fake)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("LH_DATA", None)
        else:
            os.environ["LH_DATA"] = self._old
        if self._feed is None:
            os.environ.pop("LH_FEED_CMD", None)
        else:
            os.environ["LH_FEED_CMD"] = self._feed
        shutil.rmtree(self.tmp, ignore_errors=True)

    def clone(self, name):
        d = self.tmp / name
        sh(self.tmp, "clone", "-q", str(self.origin), str(d))
        sh(d, "config", "user.name", name)
        sh(d, "config", "user.email", f"{name}@test")
        (d / ".machine").write_text(name, encoding="utf-8")
        (d / ".git" / "info" / "exclude").write_text(".machine\n", encoding="utf-8")
        return d

    def on(self, machine_dir):
        os.environ["LH_DATA"] = str(machine_dir)

    def write(self, d, rel, text):
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def test_first_push_to_empty_github_then_pull(self):
        self.on(self.a)
        self.write(self.a, "journal/laptop/2026-11.jsonl", '{"format": 1}\n')
        r = run(self.layer.sync_push())
        self.assertTrue(is_valid(r) and r["ok"], r)
        self.assertEqual(r["data"]["status"], "pushed")
        log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=self.a, capture_output=True, text=True).stdout
        self.assertTrue(log.startswith("sync(laptop): "), log)
        self.on(self.b)
        r = run(self.layer.sync_pull())
        self.assertEqual(r["data"]["status"], "pulled", r)
        self.assertTrue((self.b / "journal/laptop/2026-11.jsonl").is_file())
        self.assertEqual(run(self.layer.sync_pull())["data"]["status"], "up_to_date")

    def test_nothing_on_github_and_nothing_to_push(self):
        self.on(self.a)
        self.assertEqual(run(self.layer.sync_pull())["data"]["status"], "nothing_on_github")
        self.assertEqual(run(self.layer.sync_push())["data"]["status"], "nothing_to_push")

    def test_push_when_github_is_ahead_stops(self):
        self.on(self.a)
        self.write(self.a, "journal/laptop/x.jsonl", "1\n")
        run(self.layer.sync_push())
        self.on(self.b)
        run(self.layer.sync_pull())
        self.on(self.a)
        self.write(self.a, "journal/laptop/x.jsonl", "1\n2\n")
        run(self.layer.sync_push())
        self.on(self.b)
        self.write(self.b, "journal/pc/y.jsonl", "pc\n")
        r = run(self.layer.sync_push())
        self.assertEqual(r["error"]["kind"], "sync")
        self.assertFalse(r["error"]["retry"])
        self.assertIn("sync_pull", r["error"]["message_ru"])

    def test_diverged_pull_stops_without_merge(self):
        self.on(self.a)
        self.write(self.a, "profile.md", "v1\n")
        run(self.layer.sync_push())
        self.on(self.b)
        run(self.layer.sync_pull())
        self.on(self.a)
        self.write(self.a, "profile.md", "v2 ноутбук\n")
        run(self.layer.sync_push())
        self.on(self.b)
        self.write(self.b, "profile.md", "v2 ПК\n")
        sh(self.b, "commit", "-qam", "local")
        head_before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.b, capture_output=True,
                                     text=True).stdout
        r = run(self.layer.sync_pull())
        self.assertEqual(r["error"]["kind"], "sync")
        self.assertIn("разошлись", r["error"]["message_ru"])
        head_after = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.b, capture_output=True, text=True).stdout
        self.assertEqual(head_before, head_after)  # ничего не слито автоматически
        self.assertEqual((self.b / "profile.md").read_text(encoding="utf-8"), "v2 ПК\n")

    def test_no_network(self):
        self.on(self.a)
        sh(self.a, "remote", "set-url", "origin", str(self.tmp / "нет-такого.git"))
        self.write(self.a, "a.txt", "x")
        r = run(self.layer.sync_push())
        self.assertEqual(r["error"]["kind"], "sync")
        self.assertTrue(r["error"]["retry"])

    def test_not_a_repo(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.on(plain)
        r = run(self.layer.sync_pull())
        self.assertEqual(r["error"]["kind"], "sync")
        self.assertIn("не репозиторий", r["error"]["message_ru"])

    def test_sync_does_not_touch_google(self):
        self.on(self.a)
        run(self.layer.sync_pull())
        self.assertNotIn("open", self.fake.calls)


if __name__ == "__main__":
    unittest.main()
