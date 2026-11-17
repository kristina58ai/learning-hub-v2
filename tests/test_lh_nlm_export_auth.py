"""Выгрузка курса и продление входа (AS §7.4 export, auth_refresh; D-09)."""
import asyncio
import json
import unittest
from pathlib import Path

from lh_nlm.commands import Layer, safe_name
from lh_nlm.config import local_dir
from lh_nlm.executors.base import NoteInfo
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor()
        self.layer = Layer(lambda: self.fake)

    def test_export_notes_sources_metadata(self):
        nb = self.fake.add_notebook("LH · ML", sources=2)
        self.fake.notes[nb.id] = [NoteInfo("n1", "Градиентный спуск · 2026-11-17", "ёжик, щука"),
                                  NoteInfo("n2", 'Тема: "кавычки" / слэш?', "текст")]
        r = run(self.layer.export("ML"))
        self.assertTrue(r["ok"], r)
        out = Path(r["data"]["path"])
        self.assertTrue(str(out).startswith(str(local_dir())))
        self.assertEqual((r["data"]["notes"], r["data"]["sources"]), (2, 2))
        notes = sorted((out / "notes").glob("*.md"))
        self.assertEqual(len(notes), 2)
        self.assertIn("ёжик, щука", notes[0].read_text(encoding="utf-8"))
        self.assertIn("источник 0", (out / "sources.md").read_text(encoding="utf-8"))
        meta = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["notebook"]["title"], "LH · ML")

    def test_export_unknown_course_does_not_create(self):
        r = run(self.layer.export("Нет такого"))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertIn("notebook_ensure", r["error"]["message_ru"])
        self.assertEqual(self.fake.notebooks, {})

    def test_safe_name(self):
        self.assertEqual(safe_name('a<b>:c"d/e\\f|g?h*'), "a_b_c_d_e_f_g_h")
        self.assertEqual(safe_name("  ...  "), "без-названия")
        self.assertLessEqual(len(safe_name("я" * 200)), 60)


class AuthRefreshTest(unittest.TestCase):
    def test_refresh(self):
        fake = FakeExecutor()
        r = run(Layer(lambda: fake).auth_refresh())
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["data"]["refreshed"])
        self.assertEqual(fake.refreshed, 1)

    def test_refresh_login_expired(self):
        fake = FakeExecutor()
        fake.fail["refresh_auth"] = RuntimeError("Authentication expired")
        r = run(Layer(lambda: fake).auth_refresh())
        self.assertEqual(r["error"]["kind"], "login")


if __name__ == "__main__":
    unittest.main()
