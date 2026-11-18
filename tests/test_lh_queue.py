"""Очередь учебных дней и самопроверка (FS R-1, R-2, §2 «учебный день»; D-11, D-33)."""
import unittest

from lh.schedule import next_day, queue_kind
from lh.state import build
from lh_fixtures import DataDir, at


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML", role="main", day="A")
        self.d.course("Логика", role="support", day="A")
        self.d.course("Статистика", role="main", day="B")
        self.d.course("Английский", role="support", day="B")

    def tearDown(self):
        self.d.close()

    def test_cycle(self):
        self.assertEqual([queue_kind(i) for i in range(8)], ["A", "B", "A", "B", "A", "B", "check", "A"])

    def test_first_day_is_A_with_main_first(self):
        n = next_day(build(self.d.root))
        self.assertEqual((n["queue_pos"], n["kind"]), (0, "A"))
        self.assertEqual(n["courses"], ["ML", "Логика"])
        self.assertEqual(n["warnings"], [])

    def test_seventh_day_is_selfcheck_with_all_courses(self):
        days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07"]
        for i, day in enumerate(days):
            self.d.day(day, queue_kind(i), i)
        n = next_day(build(self.d.root))
        self.assertEqual((n["queue_pos"], n["kind"], n["kind_ru"]), (6, "check", "самопроверка"))
        self.assertEqual(sorted(n["courses"]), ["ML", "Английский", "Логика", "Статистика"])

    def test_skipped_calendar_days_do_not_move_queue(self):
        self.d.day("2026-11-02", "A", 0)
        self.d.day("2026-11-10", "B", 1)  # неделя пропуска между днями
        n = next_day(build(self.d.root))
        self.assertEqual((n["queue_pos"], n["kind"]), (2, "A"))

    def test_paused_course_not_in_day(self):
        self.d.course("Логика", role="support", day="A", status="пауза")
        self.assertEqual(next_day(build(self.d.root))["courses"], ["ML"])

    def test_two_mains_warning_and_course_without_day(self):
        self.d.course("Физика", role="main", day="A")
        self.d.course("Химия", role="support", day=None)
        w = next_day(build(self.d.root))["warnings"]
        self.assertTrue(any("два главных" in x for x in w), w)
        self.assertTrue(any("Химия" in x and "не задан день" in x for x in w), w)

    def test_interrupted_day_continues_from_step(self):
        self.d.ev("day_started", at("2026-11-02", 9), queue_pos=0, kind="A")
        self.d.ev("lesson_started", at("2026-11-02", 10), "ML", topics=["gd"])
        self.d.ev("lesson_step", at("2026-11-02", 10, 30), "ML", step=4)
        n = next_day(build(self.d.root))
        self.assertTrue(n["interrupted"])
        self.assertEqual((n["queue_pos"], n["kind"]), (0, "A"))
        self.assertEqual(n["continue"], [{"course": "ML", "lesson_no": 1, "topics": ["gd"], "last_step": 4}])

    def test_completed_interrupted_day_moves_queue_once(self):
        self.d.ev("day_started", at("2026-11-02", 9), queue_pos=0, kind="A")
        self.d.ev("day_started", at("2026-11-03", 9), queue_pos=0, kind="A")  # продолжение на следующий день
        self.d.ev("day_completed", at("2026-11-03", 20))
        n = next_day(build(self.d.root))
        self.assertEqual((n["queue_pos"], n["kind"], n["interrupted"]), (1, "B", False))

    def test_role_cannot_move_queue(self):
        """R-21: место и тип дня — по очереди, а не по данным, которые записала роль."""
        self.d.ev("day_started", at("2026-11-02", 9), queue_pos=5, kind="check")
        s = build(self.d.root)
        n = next_day(s)
        self.assertEqual((n["queue_pos"], n["kind"]), (0, "A"))
        self.assertTrue(any("по очереди" in w for w in s.warnings))

    def test_restart_with_other_kind_warns_and_resumes(self):
        self.d.ev("day_started", at("2026-11-02", 9), queue_pos=0, kind="A")
        self.d.ev("day_started", at("2026-11-02", 15), queue_pos=1, kind="B")
        s = build(self.d.root)
        n = next_day(s)
        self.assertEqual((n["queue_pos"], n["kind"], n["interrupted"]), (0, "A", True))
        self.assertTrue(any("при открытом" in w for w in s.warnings))


if __name__ == "__main__":
    unittest.main()
