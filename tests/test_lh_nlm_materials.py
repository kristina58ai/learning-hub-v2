"""Материалы урока: заказ и повторный вызов, без дублей (FS R-23, R-24; D-27)."""
import asyncio
import unittest

from lh_nlm.commands import Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor


def run(coro):
    return asyncio.run(coro)


class MaterialsTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor(steps_to_ready=2, language="en", courses=("ML",))
        self.layer = Layer(lambda: self.fake)

    def quizzes(self):
        nb = next(iter(self.fake.notebooks))
        return [a for a in self.fake.artifacts.get(nb, []) if a.kind == "quiz"]

    def test_order_then_progress_then_ready(self):
        r1 = run(self.layer.materials("ML", "Градиентный спуск"))
        self.assertTrue(is_valid(r1) and r1["ok"], r1)
        self.assertEqual(r1["data"]["status"], "ordered")
        self.assertEqual(r1["data"]["quiz"]["title"], "Градиентный спуск · тест")
        self.assertEqual(r1["data"]["mind_map"]["title"], "Градиентный спуск · карта")
        self.assertEqual(self.fake.language, "ru")  # язык аккаунта переведён на русский (T-04)
        r2 = run(self.layer.materials("ML", "Градиентный спуск"))
        self.assertEqual(r2["data"]["status"], "in_progress")
        r3 = run(self.layer.materials("ML", "Градиентный спуск"))
        self.assertEqual(r3["data"]["status"], "ready")
        self.assertIn("questions", r3["data"]["quiz"]["content"])
        self.assertEqual(len(self.quizzes()), 1)
        nb = next(iter(self.fake.notebooks))
        self.assertEqual(len(self.fake.mind_maps[nb]), 1)
        self.assertEqual(self.fake.calls.count("generate"), 1)
        self.assertEqual(self.fake.calls.count("generate_mind_map"), 1)

    def test_instructions_name_the_topic_in_russian(self):
        run(self.layer.materials("ML", "Градиентный спуск"))
        instr = self.quizzes()[0].instructions
        self.assertIn("Градиентный спуск", instr)
        self.assertIn("русском", instr)

    def test_title_overwritten_by_notebooklm_found_by_mark(self):
        """NotebookLM при готовности ставит своё название (T-12) — заказ узнаётся по метке, дубля нет."""
        run(self.layer.materials("ML", "Тема"))
        self.assertIn("Набор «Тема · тест»", self.quizzes()[0].instructions)
        run(self.layer.materials("ML", "Тема"))
        r = run(self.layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ready")
        self.assertEqual(len(self.quizzes()), 1)
        self.assertEqual(self.quizzes()[0].title, "Тема · тест")  # переименован после готовности

    def test_other_machine_without_local_registry(self):
        from lh_nlm import jobs

        run(self.layer.materials("ML", "Тема"))
        jobs._save({})  # другая машина: локального реестра нет — только метка в NotebookLM
        run(self.layer.materials("ML", "Тема"))
        jobs._save({})
        r = run(self.layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ready")
        self.assertEqual(len(self.quizzes()), 1)

    def test_registry_fallback_when_prompt_missing(self):
        fake = FakeExecutor(steps_to_ready=2, prompt_in_list=False, courses=("ML",))
        layer = Layer(lambda: fake)
        for _ in range(3):
            r = run(layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ready")
        nb = next(iter(fake.notebooks))
        self.assertEqual(len([a for a in fake.artifacts[nb] if a.kind == "quiz"]), 1)

    def test_content_not_yet_downloadable_is_in_progress(self):
        from lh_nlm.response import LayerError

        run(self.layer.materials("ML", "Тема"))
        run(self.layer.materials("ML", "Тема"))
        self.fake.fail["download_artifact"] = [LayerError("unavailable", "ещё не отдаётся")]
        r = run(self.layer.materials("ML", "Тема"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["status"], "in_progress")
        self.assertIn("повтори", r["data"]["quiz"]["note"])
        r = run(self.layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ready")
        self.assertEqual(len(self.quizzes()), 1)

    def test_rename_failure_after_ready_is_harmless(self):
        run(self.layer.materials("ML", "Тема"))
        run(self.layer.materials("ML", "Тема"))
        self.fake.fail["rename_artifact"] = RuntimeError("нельзя")
        r = run(self.layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ready")
        self.assertEqual(len(self.quizzes()), 1)

    def test_failed_is_reordered(self):
        run(self.layer.materials("ML", "Тема"))
        self.quizzes()[0].status = "failed"
        r = run(self.layer.materials("ML", "Тема"))
        self.assertEqual(r["data"]["status"], "ordered")
        self.assertIn("не собрался", r["data"]["quiz"]["note"])
        self.assertEqual(len(self.quizzes()), 2)

    def test_empty_topic(self):
        r = run(self.layer.materials("ML", ""))
        self.assertEqual(r["error"]["kind"], "library")


if __name__ == "__main__":
    unittest.main()
