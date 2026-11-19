"""Исправления по проверке перед сдачей ветки «Слой команд» (Проверяющий, 2026-11-17)."""
import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lh_nlm import cli, due
from lh_nlm.commands import Layer, order_mark
from lh_nlm.executors.base import ArtifactInfo
from lh_nlm.response import LayerError, is_valid
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


class MindMapNoDuplicateTest(unittest.TestCase):
    def test_rename_failures_do_not_duplicate_map(self):
        fake = FakeExecutor(courses=("ML",))
        layer = Layer(lambda: fake)
        fake.fail["rename_mind_map"] = [LayerError("unavailable"), LayerError("unavailable")]
        r1 = run(layer.materials("ML", "Тема"))
        self.assertTrue(r1["ok"], r1)
        nb = next(iter(fake.notebooks))
        self.assertEqual(len(fake.mind_maps[nb]), 1)
        self.assertEqual(fake.mind_maps[nb][0].title, "Майнд-карта")  # оба переименования сорвались
        r2 = run(layer.materials("ML", "Тема"))  # узнаём по номеру из реестра и переименовываем
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(len(fake.mind_maps[nb]), 1)
        self.assertEqual(fake.mind_maps[nb][0].title, "Тема · карта")


class DeckFallbackByMarkTest(unittest.TestCase):
    def test_yesterday_deck_with_notebooklm_title_is_fallback(self):
        fake = FakeExecutor()
        nb = fake.add_notebook("LH · ML", sources=1)
        fake.artifacts[nb.id] = [ArtifactInfo("old", "Экономика Карточки", "flashcards", "completed",
                                              f"{order_mark('ML 2026-11-16')}. Карточки …")]
        r = run(Layer(lambda: fake).deck("2026-11-17", due=[{"course": "ML", "topics": ["Тема"]}]))
        self.assertEqual(r["data"]["decks"][0]["fallback"], "ML 2026-11-16")

    def test_notebooks_listed_once_for_many_courses(self):
        fake = FakeExecutor(courses=[f"К{i}" for i in range(4)])
        due_list = [{"course": f"К{i}", "topics": ["т"]} for i in range(4)]
        r = run(Layer(lambda: fake).deck("2026-11-17", due=due_list))
        self.assertTrue(r["ok"], r)
        self.assertEqual(fake.calls.count("list_notebooks"), 1)
        self.assertEqual(len(r["data"]["decks"]), 4)


class DueEncodingTest(unittest.TestCase):
    def test_none_stdout_is_layer_error(self):
        proc = mock.Mock(returncode=0, stdout=None, stderr="")
        with mock.patch("lh_nlm.due.subprocess.run", return_value=proc) as m:
            with self.assertRaises(LayerError) as cm:
                due.load("2026-11-17")
        self.assertEqual(cm.exception.kind, "library")
        kw = m.call_args.kwargs
        self.assertEqual(kw["env"]["PYTHONUTF8"], "1")
        self.assertEqual(kw["errors"], "replace")
        self.assertIsNotNone(kw["stdin"])


class OutboxRetryTest(unittest.TestCase):
    def test_retry_does_not_reread_sent_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("LH_DATA")
            os.environ["LH_DATA"] = tmp
            try:
                fake = FakeExecutor(courses=("ML",))
                layer = Layer(lambda: fake)
                fake.fail["open"] = [ValueError("location=unsupported"), ValueError("location=unsupported")]
                run(layer.conspect_save("ML", "Т1", "текст 1", day="2026-11-17"))
                run(layer.conspect_save("ML", "Т2", "текст 2", day="2026-11-17"))
                fake.fail["create_note"] = [None, LayerError("unavailable")]
                r = run(layer.outbox_flush())
                self.assertTrue(r["ok"], r)
                self.assertEqual(list((Path(tmp) / "outbox" / "conspects").glob("*.md")), [])
                titles = sorted(n.title for notes in fake.notes.values() for n in notes)
                self.assertEqual(titles, ["Т1 · 2026-11-17", "Т2 · 2026-11-17"])
            finally:
                if old is None:
                    os.environ.pop("LH_DATA", None)
                else:
                    os.environ["LH_DATA"] = old


class SmallFixesTest(unittest.TestCase):
    def test_same_file_not_duplicated(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"%PDF")
        try:
            fake = FakeExecutor()
            layer = Layer(lambda: fake)
            run(layer.source_add("ML", f.name))
            r = run(layer.source_add("ML", f.name))
            self.assertEqual(r["data"]["status"], "exists")
        finally:
            os.unlink(f.name)

    def test_cli_missing_text_file_is_json_error(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["conspect_save", "ML", "Т", "--text-file", "нет-такого.md"],
                            layer_factory=lambda: Layer(lambda: FakeExecutor()))
        r = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertTrue(is_valid(r))
        self.assertEqual(r["error"]["kind"], "library")

    def test_unknown_error_retried_once(self):
        fake = FakeExecutor()
        fake.fail["list_notebooks"] = [KeyError("сбой"), None]
        r = run(Layer(lambda: fake).notebook_ensure("ML"))
        self.assertTrue(r["ok"], r)

    def test_own_validation_not_retried(self):
        fake = FakeExecutor()
        r = run(Layer(lambda: fake).materials("ML", " "))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertEqual(fake.calls.count("ensure_language"), 0)

    def test_sync_timeout_is_sync_kind(self):
        async def slow(_ex):
            await asyncio.sleep(1)

        r = run(Layer(lambda: FakeExecutor(), budget_s=0.2).run("sync_push", slow, google=False,
                                                                retry_unavailable=False))
        self.assertEqual(r["error"]["kind"], "sync")


if __name__ == "__main__":
    unittest.main()
