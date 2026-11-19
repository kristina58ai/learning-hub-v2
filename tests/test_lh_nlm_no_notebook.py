"""Курс без блокнота (D-51): колода, материалы, конспект и очередь блокнот не заводят — только notebook_ensure и
source_add (шаг «блокнот и источники» старта курса)."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from lh_nlm.commands import NO_NOTEBOOK, Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


DUE = [{"course": "ML", "topics": ["Градиентный спуск"]}, {"course": "Экономика", "topics": ["Спрос"]}]


class DeckWithoutNotebookTest(unittest.TestCase):
    def test_course_without_notebook_skipped_other_ordered(self):
        fake = FakeExecutor(courses=("ML",))
        r = run(Layer(lambda: fake).deck("2026-11-19", due=DUE))
        self.assertTrue(is_valid(r) and r["ok"], r)
        self.assertEqual(r["data"]["status"], "ordered")  # курс без блокнота на общий статус не влияет
        ml, econ = r["data"]["decks"]
        self.assertEqual(ml["status"], "ordered")
        self.assertEqual((econ["status"], econ["notebook_id"]), (NO_NOTEBOOK, None))
        self.assertIn("Методист", econ["message_ru"])
        self.assertNotIn("fallback", econ)
        self.assertNotIn("create_notebook", fake.calls)
        self.assertEqual([n.title for n in fake.notebooks.values()], ["LH · ML"])

    def test_all_without_notebook(self):
        fake = FakeExecutor()
        r = run(Layer(lambda: fake).deck("2026-11-19", due=DUE))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["status"], NO_NOTEBOOK)
        self.assertEqual(fake.notebooks, {})
        self.assertNotIn("generate", fake.calls)


class MaterialsWithoutNotebookTest(unittest.TestCase):
    def test_no_notebook_is_ok_without_order(self):
        fake = FakeExecutor()
        r = run(Layer(lambda: fake).materials("Экономика", "Спрос"))
        self.assertTrue(is_valid(r) and r["ok"], r)
        self.assertEqual((r["data"]["status"], r["data"]["notebook_id"]), (NO_NOTEBOOK, None))
        self.assertIn("без материалов", r["data"]["message_ru"])
        self.assertEqual(fake.notebooks, {})
        self.assertFalse({"generate", "generate_mind_map", "create_notebook"} & set(fake.calls))


class ConspectWithoutNotebookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("LH_DATA")
        os.environ["LH_DATA"] = self.tmp.name

    def tearDown(self):
        if self._old is None:
            os.environ.pop("LH_DATA", None)
        else:
            os.environ["LH_DATA"] = self._old
        self.tmp.cleanup()

    def outbox_files(self):
        d = Path(self.tmp.name) / "outbox" / "conspects"
        return sorted(d.glob("*.md")) if d.is_dir() else []

    def test_queued_until_notebook_then_flushed(self):
        fake = FakeExecutor(courses=("ML",))
        layer = Layer(lambda: fake)
        r = run(layer.conspect_save("Экономика", "Спрос", "текст про спрос", day="2026-11-19"))
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["data"]["status"], r["data"]["reason"]), ("queued", NO_NOTEBOOK))
        self.assertIn("блокнот курса будет заведён", r["data"]["message_ru"])
        self.assertNotIn("create_notebook", fake.calls)
        run(layer.conspect_save("ML", "Градиент", "текст ML", day="2026-11-19"))  # у ML блокнот есть — сразу
        self.assertEqual(len(self.outbox_files()), 1)

        f = run(layer.outbox_flush())  # блокнота всё ещё нет — конспект ждёт, ничего не заведено
        self.assertTrue(f["ok"], f)
        self.assertEqual((f["data"]["sent"], f["data"]["left"]), (0, 1))
        self.assertEqual(f["data"]["waiting"][0]["course"], "Экономика")
        self.assertEqual(len(self.outbox_files()), 1)
        self.assertEqual([n.title for n in fake.notebooks.values()], ["LH · ML"])

        run(layer.notebook_ensure("Экономика"))  # шаг «блокнот и источники»
        f = run(layer.outbox_flush())
        self.assertEqual((f["data"]["sent"], f["data"]["left"], f["data"]["waiting"]), (1, 0, []))
        self.assertEqual(self.outbox_files(), [])
        titles = sorted(n.title for notes in fake.notes.values() for n in notes)
        self.assertEqual(titles, ["Градиент · 2026-11-19", "Спрос · 2026-11-19"])


class NotebookWithoutSourcesTest(unittest.TestCase):
    """Блокнот заведён, а источников ещё нет (шаг 4 оборвался после notebook_ensure) — колоду и материалы не
    заказываем: карточки без источников выйдут пустыми или не о том."""

    def test_deck_and_materials_skip_empty_notebook(self):
        fake = FakeExecutor()
        nb = fake.add_notebook("LH · Экономика")  # без источников
        layer = Layer(lambda: fake)
        r = run(layer.deck("2026-11-19", due=DUE[1:]))
        econ = r["data"]["decks"][0]
        self.assertEqual((r["data"]["status"], econ["status"], econ["notebook_id"]), (NO_NOTEBOOK, NO_NOTEBOOK, nb.id))
        self.assertIn("нет источников", econ["message_ru"])
        m = run(layer.materials("Экономика", "Спрос"))
        self.assertEqual((m["data"]["status"], m["data"]["notebook_id"]), (NO_NOTEBOOK, nb.id))
        self.assertNotIn("generate", fake.calls)

    def test_zero_counter_rechecked_by_source_list(self):
        """Счётчик источников в списке блокнотов может быть не заполнен — тогда смотрим список источников."""
        class ZeroCounter(FakeExecutor):
            async def list_notebooks(self):
                nbs = await super().list_notebooks()
                for x in nbs:
                    x.sources_count = 0
                return nbs

        fake = ZeroCounter(courses=("Экономика",))
        r = run(Layer(lambda: fake).deck("2026-11-19", due=DUE[1:]))
        self.assertEqual(r["data"]["decks"][0]["status"], "ordered")
        self.assertIn("list_sources", fake.calls)


class EnsureAndSourceStillCreateTest(unittest.TestCase):
    def test_notebook_ensure_creates(self):
        fake = FakeExecutor()
        r = run(Layer(lambda: fake).notebook_ensure("Экономика"))
        self.assertTrue(r["ok"] and r["data"]["created"], r)
        self.assertEqual([n.title for n in fake.notebooks.values()], ["LH · Экономика"])


if __name__ == "__main__":
    unittest.main()
