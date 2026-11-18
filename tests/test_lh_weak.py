"""Слабые места, «застрял», перерыв (FS R-4–R-7, §2 «слабое место»; D-11, D-35)."""
import unittest
from datetime import date

from lh.schedule import is_break, stuck
from lh.state import build
from lh_fixtures import DataDir, at

TOPICS = [("gd", "Градиентный спуск"), ("lr", "Линейная регрессия"), ("reg", "Регуляризация")]


class WeakSpotTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")
        self.d.program("ML", TOPICS)
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])

    def tearDown(self):
        self.d.close()

    def weak(self):
        return build(self.d.root).active_weak("ML")

    def test_sources(self):
        self.d.ev("practice_error", at("2026-11-03"), "ML", "gd")
        self.assertEqual(self.weak()[0].source, "practice")

    def test_selfcheck_error(self):
        self.d.ev("minitest_answer", at("2026-11-03"), "ML", "gd", correct=False, context="selfcheck")
        self.assertEqual(self.weak()[0].source, "selfcheck")

    def test_open_in_work_closed(self):
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"])
        self.assertEqual(self.weak()[0].status, "open")
        self.d.ev("lesson_started", at("2026-11-06"), "ML", topics=["gd", "reg"])
        self.assertEqual(self.weak()[0].status, "in_work")  # следующий урок курса начался с него
        self.d.ev("minitest_answer", at("2026-11-06", 10, 2), "ML", "gd", correct=True)
        self.assertEqual(self.weak(), [])
        s = build(self.d.root)
        self.assertEqual(s.weak_history[0].status, "closed")
        self.assertEqual(s.topics[("ML", "gd")].state, "review")

    def test_correct_in_same_minitest_does_not_close(self):
        self.d.ev("lesson_started", at("2026-11-04"), "ML", topics=["lr"])
        self.d.ev("minitest_answer", at("2026-11-04", 10, 1), "ML", "gd", correct=False)
        self.d.ev("minitest_answer", at("2026-11-04", 10, 2), "ML", "gd", correct=True)
        self.assertEqual(len(self.weak()), 1)

    def test_reopen_after_close(self):
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"])
        self.d.ev("minitest_answer", at("2026-11-06"), "ML", "gd", correct=True)
        self.d.ev("minitest_answer", at("2026-11-09"), "ML", "gd", correct=False)
        s = build(self.d.root)
        self.assertEqual(len(s.active_weak("ML")), 1)
        self.assertEqual(len(s.weak_history), 2)

    def test_manual_events(self):
        self.d.ev("weak_opened", at("2026-11-03"), "ML", "reg")
        self.assertEqual(self.weak()[0].topic, "reg")
        self.d.ev("weak_closed", at("2026-11-04"), "ML", "reg")
        s = build(self.d.root)
        self.assertEqual(len(s.active_weak("ML")), 1)  # закрывает только мини-тест (R-6, R-21)
        self.assertTrue(any("weak_closed" in w for w in s.warnings))

    def test_new_error_in_work_reopens(self):
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"])            # урок 2: открыто
        self.d.ev("lesson_started", at("2026-11-06"), "ML", topics=["reg"])  # урок 3: в работе
        self.assertEqual(self.weak()[0].status, "in_work")
        self.d.ev("minitest_answer", at("2026-11-06", 10, 1), "ML", "gd", correct=False)
        self.assertEqual(self.weak()[0].status, "open")  # снова ошибка (FS §2)
        self.d.ev("minitest_answer", at("2026-11-06", 10, 2), "ML", "gd", correct=True)
        self.assertEqual(len(self.weak()), 1)  # тот же урок — не «следующий» мини-тест
        self.d.ev("lesson_closed", at("2026-11-06", 11), "ML")
        self.d.ev("lesson_started", at("2026-11-09"), "ML", topics=["reg"])
        self.d.ev("minitest_answer", at("2026-11-09", 10, 1), "ML", "gd", correct=True)
        self.assertEqual(self.weak(), [])

    def test_selfcheck_correct_does_not_close(self):
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"])
        self.d.ev("minitest_answer", at("2026-11-08"), "ML", "gd", correct=True, context="selfcheck")
        self.assertEqual(len(self.weak()), 1)

    def test_practice_error_not_closed_later_in_same_lesson_next_day(self):
        self.d.ev("lesson_started", at("2026-11-04", 22), "ML", topics=["lr"])
        self.d.ev("practice_error", at("2026-11-04", 23), "ML", "gd")
        self.d.ev("minitest_answer", at("2026-11-05", 0, 30), "ML", "gd", correct=True)  # урок тот же
        self.assertEqual(len(self.weak()), 1)


class StuckTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")
        self.d.program("ML", TOPICS)

    def tearDown(self):
        self.d.close()

    def test_two_lessons_in_a_row_same_topic(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["gd"])
        self.d.lesson("ML", "2026-11-04", ["gd"], errors=["gd"])
        self.assertEqual(stuck(build(self.d.root), "ML"), ["gd"])

    def test_not_in_a_row(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["gd"])
        self.d.lesson("ML", "2026-11-04", ["lr"])
        self.d.lesson("ML", "2026-11-06", ["gd"], errors=["gd"])
        self.assertEqual(stuck(build(self.d.root), "ML"), [])

    def test_different_topics(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["gd"])
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["lr"])
        self.assertEqual(stuck(build(self.d.root), "ML"), [])

    def test_practice_error_counts(self):
        self.d.ev("lesson_started", at("2026-11-02"), "ML", topics=["gd"])
        self.d.ev("practice_error", at("2026-11-02", 10, 30), "ML", "gd")
        self.d.ev("lesson_closed", at("2026-11-02", 11), "ML")
        self.d.lesson("ML", "2026-11-04", ["gd"], errors=["gd"])
        self.assertEqual(stuck(build(self.d.root), "ML"), ["gd"])

    def test_open_lesson_not_counted(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["gd"])
        self.d.ev("lesson_started", at("2026-11-04"), "ML", topics=["gd"])
        self.d.ev("minitest_answer", at("2026-11-04", 10, 1), "ML", "gd", correct=False)
        self.assertEqual(stuck(build(self.d.root), "ML"), [])  # урок не закрыт — ещё не «два урока»


class BreakTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")

    def tearDown(self):
        self.d.close()

    def test_no_days_no_break(self):
        self.assertFalse(is_break(build(self.d.root), date(2026, 11, 30)))

    def test_three_days(self):
        self.d.day("2026-11-02", "A", 0)
        s = build(self.d.root)
        self.assertFalse(is_break(s, date(2026, 11, 4)))  # 2 дня
        self.assertTrue(is_break(s, date(2026, 11, 5)))   # 3 дня


if __name__ == "__main__":
    unittest.main()
