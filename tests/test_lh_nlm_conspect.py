"""Конспект и outbox (FS R-12, R-22; AS §7.4 conspect_save, outbox_flush)."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from lh_nlm.commands import Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor

GATE = "access gate (location=unsupported)"


def run(coro):
    return asyncio.run(coro)


class ConspectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("LH_DATA")
        os.environ["LH_DATA"] = self.tmp.name
        self.fake = FakeExecutor(courses=("ML", "Логика"))
        self.layer = Layer(lambda: self.fake)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("LH_DATA", None)
        else:
            os.environ["LH_DATA"] = self._old
        self.tmp.cleanup()

    def outbox_files(self):
        d = Path(self.tmp.name) / "outbox" / "conspects"
        return sorted(d.glob("*.md")) if d.is_dir() else []

    def test_saved_then_exists(self):
        text = "Градиент — направление наискорейшего роста; ёжик, щука."
        r1 = run(self.layer.conspect_save("ML", "Градиентный спуск", text, day="2026-11-17"))
        self.assertTrue(is_valid(r1) and r1["ok"], r1)
        self.assertEqual(r1["data"]["status"], "saved")
        self.assertEqual(r1["data"]["title"], "Градиентный спуск · 2026-11-17")
        r2 = run(self.layer.conspect_save("ML", "Градиентный спуск", text, day="2026-11-17"))
        self.assertEqual(r2["data"]["status"], "exists")
        self.assertEqual(r1["data"]["note_id"], r2["data"]["note_id"])
        nb = next(iter(self.fake.notes))
        self.assertEqual(len(self.fake.notes[nb]), 1)
        self.assertEqual(self.fake.notes[nb][0].content, text)

    def test_queued_when_vpn_off(self):
        self.fake.fail["open"] = ValueError(GATE)
        r = run(self.layer.conspect_save("ML", "Градиентный спуск", "текст ёжик", day="2026-11-17"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["status"], "queued")
        self.assertEqual(r["data"]["reason"], "vpn")
        self.assertIn("outbox_flush", r["data"]["message_ru"])
        files = self.outbox_files()
        self.assertEqual(len(files), 1)
        self.assertIn("текст ёжик", files[0].read_text(encoding="utf-8"))

    def test_flush_sends_and_deletes(self):
        self.fake.fail["open"] = [ValueError(GATE), ValueError(GATE)]
        run(self.layer.conspect_save("ML", "Тема 1", "текст 1", day="2026-11-17"))
        run(self.layer.conspect_save("Логика", "Тема 2", "текст 2", day="2026-11-17"))
        self.assertEqual(len(self.outbox_files()), 2)
        r = run(self.layer.outbox_flush())
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["sent"], 2)
        self.assertEqual(r["data"]["left"], 0)
        self.assertEqual(self.outbox_files(), [])
        titles = sorted(n.title for notes in self.fake.notes.values() for n in notes)
        self.assertEqual(titles, ["Тема 1 · 2026-11-17", "Тема 2 · 2026-11-17"])

    def test_flush_empty_does_not_touch_google(self):
        r = run(self.layer.outbox_flush())
        self.assertEqual(r["data"], {"sent": 0, "left": 0, "notes": [], "waiting": []})
        self.assertNotIn("open", self.fake.calls)

    def test_flush_keeps_files_when_still_down(self):
        self.fake.fail["open"] = ValueError(GATE)
        run(self.layer.conspect_save("ML", "Тема", "текст", day="2026-11-17"))
        self.fake.fail["open"] = ValueError(GATE)
        r = run(self.layer.outbox_flush())
        self.assertEqual(r["error"]["kind"], "vpn")
        self.assertEqual(len(self.outbox_files()), 1)

    def test_library_error_not_queued(self):
        self.fake.fail["create_note"] = KeyError("x")
        r = run(self.layer.conspect_save("ML", "Тема", "текст"))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertEqual(self.outbox_files(), [])

    def test_no_data_dir_reports_loss_risk(self):
        os.environ.pop("LH_DATA", None)
        self.fake.fail["open"] = ValueError(GATE)
        r = run(self.layer.conspect_save("ML", "Тема", "текст"))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertIn("вручную", r["error"]["message_ru"])

    def test_empty_text(self):
        r = run(self.layer.conspect_save("ML", "Тема", "  "))
        self.assertEqual(r["error"]["kind"], "library")


if __name__ == "__main__":
    unittest.main()
