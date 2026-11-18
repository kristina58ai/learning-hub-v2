"""Сроки повторения и отложенный тест (FS R-12, R-13, R-15; D-12)."""
import unittest
from datetime import date

from lh.schedule import delayed_tests, due_reviews
from lh.state import build
from lh_fixtures import DataDir, at

TOPICS = [("gd", "Градиентный спуск"), ("lr", "Линейная регрессия"), ("reg", "Регуляризация")]


class ReviewsTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")
        self.d.program("ML", TOPICS)
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])

    def tearDown(self):
        self.d.close()

    def t(self, tid="gd"):
        return build(self.d.root).topics[("ML", tid)]

    def test_week_month_and_delayed(self):
        t = self.t()
        self.assertEqual(t.reviews, [date(2026, 11, 9), date(2026, 12, 2)])
        self.assertEqual(t.delayed_due, date(2026, 12, 2))
        s = build(self.d.root)
        self.assertEqual(delayed_tests(s, "ML", date(2026, 12, 1)), [])
        self.assertEqual(delayed_tests(s, "ML", date(2026, 12, 2)), ["gd"])

    def test_due_reviews_by_date(self):
        t = self.t()
        self.assertEqual(due_reviews(t, date(2026, 11, 8)), [])
        self.assertEqual(due_reviews(t, date(2026, 11, 9)), [date(2026, 11, 9)])
        self.assertEqual(due_reviews(t, date(2026, 12, 5)), [date(2026, 11, 9), date(2026, 12, 2)])

    def test_delayed_80_consolidates(self):
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "gd", score=85)
        t = self.t()
        self.assertEqual(t.state, "consolidated")
        self.assertIsNone(t.delayed_due)
        self.assertEqual(due_reviews(t, date(2027, 1, 1)), [])

    def test_delayed_exactly_80_consolidates(self):
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "gd", score=80)
        self.assertEqual(self.t().state, "consolidated")

    def test_delayed_below_80_is_weak(self):
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "gd", score=60)
        t = self.t()
        self.assertEqual(t.state, "weak")
        self.assertEqual(t.weak.source, "delayed")
        self.assertIsNone(t.delayed_due)

    def test_repassed_topic_gets_new_schedule(self):
        self.d.lesson("ML", "2026-11-20", ["gd"], passed=["gd"])
        self.assertEqual(self.t().reviews, [date(2026, 11, 27), date(2026, 12, 20)])


class CutTopicsTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")

    def tearDown(self):
        self.d.close()

    def test_entry_test_cut_gets_schedule_at_once(self):
        self.d.program("ML", TOPICS)
        self.d.ev("entry_test_done", at("2026-11-01"), "ML", level="высокий", added=[], cut=["lr"])
        t = build(self.d.root).topics[("ML", "lr")]
        self.assertEqual(t.state, "cut")
        self.assertEqual(t.reviews, [date(2026, 11, 8), date(2026, 12, 1)])

    def test_program_mark_cut_from_approval_date(self):
        self.d.program("ML", TOPICS, marks={"reg": "(урезана)"})
        s = build(self.d.root)
        self.assertEqual((s.topics[("ML", "reg")].state, s.topics[("ML", "reg")].reviews), ("cut", []))
        self.d.ev("program_approved", at("2026-11-01"), "ML", version=1)
        t = build(self.d.root).topics[("ML", "reg")]
        self.assertEqual(t.reviews[0], date(2026, 11, 8))

    def test_error_on_cut_topic_returns_it(self):
        self.d.program("ML", TOPICS)
        self.d.ev("entry_test_done", at("2026-11-01"), "ML", level="высокий", added=[], cut=["lr"])
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["lr"], passed=["gd"])
        t = build(self.d.root).topics[("ML", "lr")]
        # R-15: ошибка по урезанной возвращает её в уроки — слабое место, сроков нет до нового прохождения
        self.assertEqual((t.state, t.back_to_lessons, t.reviews, t.delayed_due), ("weak", True, [], None))
        self.d.lesson("ML", "2026-11-04", ["lr"], passed=["lr"])
        t = build(self.d.root).topics[("ML", "lr")]
        self.assertEqual((t.back_to_lessons, t.reviews[0]), (False, date(2026, 11, 11)))
        self.d.ev("minitest_answer", at("2026-11-06"), "ML", "lr", correct=True)
        t = build(self.d.root).topics[("ML", "lr")]
        self.assertEqual((t.state, t.reviews[0]), ("review", date(2026, 11, 13)))  # закрыто — сроки от закрытия

    def test_cut_topic_closed_without_lesson_waits_for_lesson(self):
        self.d.program("ML", TOPICS)
        self.d.ev("entry_test_done", at("2026-11-01"), "ML", level="высокий", added=[], cut=["lr"])
        self.d.lesson("ML", "2026-11-02", ["gd"], errors=["lr"], passed=["gd"])
        self.d.lesson("ML", "2026-11-04", ["reg"])
        self.d.ev("minitest_answer", at("2026-11-04", 10, 3), "ML", "lr", correct=True)  # следующий урок, без ошибки
        t = build(self.d.root).topics[("ML", "lr")]
        self.assertEqual((t.state, t.back_to_lessons, t.weak.status), ("program", True, "closed"))

    def test_error_on_program_cut_mark_also_returns(self):
        self.d.program("ML", TOPICS, marks={"reg": "(урезана)"})
        self.d.ev("program_approved", at("2026-11-01"), "ML", version=1)
        self.d.ev("practice_error", at("2026-11-02"), "ML", "reg")
        t = build(self.d.root).topics[("ML", "reg")]
        self.assertEqual((t.state, t.back_to_lessons), ("weak", True))

    def test_closed_weak_gets_new_schedule(self):
        self.d.program("ML", TOPICS)
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "gd", score=60)  # <80 % — слабое место
        t = build(self.d.root).topics[("ML", "gd")]
        self.assertEqual((t.state, t.delayed_due), ("weak", None))
        self.d.lesson("ML", "2026-12-03", ["lr"])
        self.d.ev("minitest_answer", at("2026-12-04"), "ML", "gd", correct=True)
        t = build(self.d.root).topics[("ML", "gd")]
        self.assertEqual((t.state, t.reviews, t.delayed_due),
                         ("review", [date(2026, 12, 11), date(2027, 1, 3)], date(2027, 1, 3)))
        self.d.ev("delayed_test", at("2027-01-03"), "ML", "gd", score=85)
        self.assertEqual(build(self.d.root).topics[("ML", "gd")].state, "consolidated")  # может закрепиться


if __name__ == "__main__":
    unittest.main()
