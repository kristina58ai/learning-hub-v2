"""Проекция журналов (AS §6.3; FS §2; D-25, D-35)."""
import unittest
from datetime import date

from lh.state import build
from lh_fixtures import DataDir, at

TOPICS = [("gd", "Градиентный спуск"), ("lr", "Линейная регрессия"), ("reg", "Регуляризация")]


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir("laptop")
        self.d.course("ML")
        self.d.program("ML", TOPICS)

    def tearDown(self):
        self.d.close()

    def test_topics_from_program(self):
        s = build(self.d.root)
        self.assertEqual([t.id for t in s.course_topics("ML")], ["gd", "lr", "reg"])
        self.assertTrue(all(t.state == "program" for t in s.course_topics("ML")))

    def test_lesson_moves_topic_and_passed_gets_schedule(self):
        self.d.ev("lesson_started", at("2026-11-02"), "ML", topics=["gd"])
        s = build(self.d.root)
        self.assertEqual(s.topics[("ML", "gd")].state, "lessons")
        self.d.ev("topic_passed", at("2026-11-02", 11), "ML", "gd")
        self.d.ev("lesson_closed", at("2026-11-02", 12), "ML", topics=["gd"])
        t = build(self.d.root).topics[("ML", "gd")]
        self.assertEqual(t.state, "review")
        self.assertEqual(t.reviews, [date(2026, 11, 9), date(2026, 12, 2)])
        self.assertEqual(t.delayed_due, date(2026, 12, 2))

    def test_laptop_error_visible_on_pc(self):
        """D-25: ошибка мини-теста на ноутбуке после синхронизации видна на ПК."""
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"], passed=["lr"])
        self.d.use("pc")  # данные синхронизированы — ПК читает журнал ноутбука из своей папки данных
        s = build(self.d.root)
        weak = s.active_weak("ML")
        self.assertEqual([(w.topic, w.source) for w in weak], [("gd", "minitest")])
        self.assertEqual(s.topics[("ML", "gd")].state, "weak")

    def test_two_journals_interleave(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        self.d.use("pc")
        self.d.lesson("ML", "2026-11-03", ["lr"], errors=["gd"], passed=["lr"])
        self.d.use("laptop")
        self.d.ev("lesson_started", at("2026-11-05"), "ML", topics=["reg"])
        self.d.ev("minitest_answer", at("2026-11-05", 10, 3), "ML", "gd", correct=True)
        s = build(self.d.root)
        self.assertEqual([ls.no for ls in s.lessons["ML"]], [1, 2, 3])
        self.assertEqual(s.active_weak("ML"), [])  # закрыто мини-тестом следующего урока на другой машине
        self.assertEqual(s.topics[("ML", "gd")].state, "review")

    def test_days_and_resume(self):
        self.d.ev("day_started", at("2026-11-02", 9), queue_pos=0, kind="A")
        self.d.ev("day_started", at("2026-11-02", 15), queue_pos=0, kind="A")  # вернулся после обрыва
        self.d.ev("day_completed", at("2026-11-02", 20))
        s = build(self.d.root)
        self.assertEqual(len(s.days), 1)
        self.assertEqual(s.days[0].resumed, 1)
        self.assertIsNone(s.open_day())

    def test_unknown_course_warns(self):
        self.d.ev("topic_passed", at("2026-11-02"), "Нет-такого", "x")
        s = build(self.d.root)
        self.assertTrue(any("неизвестного курса" in w for w in s.warnings))

    def test_draft_program_has_no_topics(self):
        self.d.course("Логика", role="support")
        self.d.program("Логика", [("imp", "Импликация")], status="черновик")
        s = build(self.d.root)
        self.assertIsNone(s.programs["Логика"])
        self.assertEqual(s.course_topics("Логика"), [])


if __name__ == "__main__":
    unittest.main()
