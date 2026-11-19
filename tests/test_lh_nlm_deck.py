"""Колоды по курсам на дату (FS R-14; D-23, D-27, D-29)."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

from lh_nlm import due
from lh_nlm.commands import Layer
from lh_nlm.executors.base import ArtifactInfo
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


DUE = [{"course": "ML", "topics": ["Градиентный спуск", "Регуляризация"]},
       {"course": "Логика", "topics": ["Импликация"]},
       {"course": "Английский для чтения", "topics": []}]


class DeckTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor(steps_to_ready=2, courses=("ML", "Логика"))
        self.layer = Layer(lambda: self.fake)
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(DUE, f, ensure_ascii=False)
        f.close()
        self.due_file = f.name

    def tearDown(self):
        os.unlink(self.due_file)

    def decks(self, course):
        nb = next(n.id for n in self.fake.notebooks.values() if n.title == f"LH · {course}")
        return [a for a in self.fake.artifacts.get(nb, []) if a.kind == "flashcards"]

    def test_one_deck_per_course_with_due_topics(self):
        r = run(self.layer.deck("2026-11-17", self.due_file))
        self.assertTrue(is_valid(r) and r["ok"], r)
        self.assertEqual(r["data"]["status"], "ordered")
        names = [x["deck"] for x in r["data"]["decks"]]
        self.assertEqual(names, ["ML 2026-11-17", "Логика 2026-11-17"])  # курс без тем — без колоды
        self.assertIn("«Регуляризация»", self.decks("ML")[0].instructions)

    def test_repeat_same_date_no_duplicate(self):
        run(self.layer.deck("2026-11-17", self.due_file))
        r2 = run(self.layer.deck("2026-11-17", self.due_file))
        self.assertEqual(r2["data"]["status"], "in_progress")
        r3 = run(self.layer.deck("2026-11-17", self.due_file))
        self.assertEqual(r3["data"]["status"], "ready")
        self.assertEqual(len(self.decks("ML")), 1)
        self.assertEqual(len(self.decks("Логика")), 1)
        self.assertNotIn("content", r3["data"]["decks"][0])

    def test_next_date_new_deck(self):
        run(self.layer.deck("2026-11-17", self.due_file))
        run(self.layer.deck("2026-11-18", self.due_file))
        marks = sorted(a.instructions.split(".")[0] for a in self.decks("ML"))
        self.assertEqual(marks, ["Набор «ML 2026-11-17»", "Набор «ML 2026-11-18»"])
        for _ in range(3):
            run(self.layer.deck("2026-11-18", self.due_file))
        self.assertIn("ML 2026-11-18", [a.title for a in self.decks("ML")])  # готовая получила наше название
        self.assertEqual(len(self.decks("ML")), 2)

    def test_fallback_yesterday(self):
        nb = next(n for n in self.fake.notebooks.values() if n.title == "LH · ML")
        self.fake.artifacts[nb.id] = [ArtifactInfo("old", "ML 2026-11-16", "flashcards", "completed")]
        r = run(self.layer.deck("2026-11-17", self.due_file))
        ml = r["data"]["decks"][0]
        self.assertEqual(ml["status"], "ordered")
        self.assertEqual(ml["fallback"], "ML 2026-11-16")

    def test_nothing_due_no_google(self):
        with open(self.due_file, "w", encoding="utf-8") as f:
            json.dump([{"course": "ML", "topics": []}], f)
        r = run(self.layer.deck("2026-11-17", self.due_file))
        self.assertEqual(r["data"]["status"], "nothing_due")
        self.assertNotIn("open", self.fake.calls)

    def test_bad_date(self):
        r = run(self.layer.deck("17.11.2026", self.due_file))
        self.assertEqual(r["error"]["kind"], "library")

    def test_lh_missing_suggests_due_file(self):
        r = run(self.layer.deck("2026-11-17"))  # пакета lh в этой ветке нет
        self.assertEqual(r["error"]["kind"], "library")
        self.assertIn("--due-file", r["error"]["message_ru"])

    def test_lh_contract_parsed(self):
        fake_proc = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "data": DUE[:1]}), stderr="")
        with mock.patch("lh_nlm.due.subprocess.run", return_value=fake_proc) as m:
            got = due.load("2026-11-17")
        self.assertEqual(got, [{"course": "ML", "topics": ["Градиентный спуск", "Регуляризация"]}])
        self.assertEqual(m.call_args[0][0][1:], ["-m", "lh", "due", "2026-11-17", "--json"])

    def test_parse_rejects_bad_shape(self):
        with self.assertRaises(ValueError):
            due.parse([{"topics": ["x"]}])
        with self.assertRaises(ValueError):
            due.parse({"course": "ML"})


if __name__ == "__main__":
    unittest.main()
