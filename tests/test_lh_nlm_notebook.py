"""Блокнот курса и источник (AS §7.4 notebook_ensure, source_add; D-28)."""
import asyncio
import os
import tempfile
import unittest

from lh_nlm.commands import Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


class NotebookEnsureTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor()
        self.layer = Layer(lambda: self.fake)

    def test_creates_then_finds(self):
        r1 = run(self.layer.notebook_ensure("ML"))
        self.assertTrue(is_valid(r1) and r1["ok"], r1)
        self.assertTrue(r1["data"]["created"])
        self.assertEqual(r1["data"]["title"], "LH · ML")
        r2 = run(self.layer.notebook_ensure("ML"))
        self.assertFalse(r2["data"]["created"])
        self.assertEqual(r1["data"]["notebook_id"], r2["data"]["notebook_id"])
        self.assertEqual(len(self.fake.notebooks), 1)

    def test_other_title_not_matched(self):
        self.fake.add_notebook("LH проверка")
        r = run(self.layer.notebook_ensure("проверка"))
        self.assertTrue(r["data"]["created"])

    def test_empty_course(self):
        r = run(self.layer.notebook_ensure("  "))
        self.assertEqual(r["error"]["kind"], "library")


class SourceAddTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor()
        self.layer = Layer(lambda: self.fake)

    def test_url(self):
        r = run(self.layer.source_add("ML", "https://ru.wikipedia.org/wiki/Эластичность"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["sources_count"], 1)
        self.assertIsNone(r["data"]["warning"])

    def test_same_url_not_duplicated(self):
        run(self.layer.source_add("ML", "https://example.com/a"))
        r = run(self.layer.source_add("ML", "https://example.com/a/"))
        self.assertEqual(r["data"]["status"], "exists")
        nb = next(iter(self.fake.notebooks))
        self.assertEqual(len(self.fake.sources[nb]), 1)

    def test_file(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"%PDF-1.4")
        try:
            r = run(self.layer.source_add("ML", f.name))
            self.assertTrue(r["ok"], r)
        finally:
            os.unlink(f.name)

    def test_bad_target(self):
        r = run(self.layer.source_add("ML", "не ссылка"))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertNotIn("add_source", self.fake.calls)

    def test_warning_from_45(self):
        self.fake.add_notebook("LH · ML", sources=44)
        r = run(self.layer.source_add("ML", "https://example.com/45"))
        self.assertEqual(r["data"]["sources_count"], 45)
        self.assertIn("45 источников из 50", r["data"]["warning"])

    def test_refuse_at_50(self):
        self.fake.add_notebook("LH · ML", sources=50)
        r = run(self.layer.source_add("ML", "https://example.com/51"))
        self.assertEqual(r["error"]["kind"], "limit")
        self.assertFalse(r["error"]["retry"])
        self.assertNotIn("add_source", self.fake.calls)


if __name__ == "__main__":
    unittest.main()
