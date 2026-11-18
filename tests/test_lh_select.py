"""Отбор тем: для колоды (D-29, D-41, R-14) и для мини-теста (R-3, R-4, D-34)."""
import unittest
from datetime import date

from lh.schedule import due, minitest
from lh.state import build
from lh_fixtures import DataDir, at
from lh_nlm.due import parse as nlm_parse

TOPICS = [("t%d" % i, "Тема %d" % i) for i in range(1, 13)]


class DueTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")
        self.d.course("Логика", role="support")
        self.d.program("ML", TOPICS[:3])
        self.d.lesson("ML", "2026-11-02", ["t1"], passed=["t1"])

    def tearDown(self):
        self.d.close()

    def due_ml(self, day):
        return next(x for x in due(build(self.d.root), day) if x["course"] == "ML")

    def test_contract_shape_and_layer_parses_it(self):
        out = due(build(self.d.root), date(2026, 11, 9))
        self.assertEqual(out, [{"course": "ML", "topics": ["Тема 1"], "topic_ids": ["t1"]},
                               {"course": "Логика", "topics": [], "topic_ids": []}])
        self.assertEqual(nlm_parse(out)[0], {"course": "ML", "topics": ["Тема 1"]})
        self.assertEqual(nlm_parse({"ok": True, "data": out})[1], {"course": "Логика", "topics": []})

    def test_before_due_nothing(self):
        self.assertEqual(self.due_ml(date(2026, 11, 8))["topics"], [])

    def test_deck_covers_until_next_review(self):
        self.d.ev("deck_ordered", at("2026-11-09", 21), "ML", date="2026-11-09", topics=["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 10))["topics"], [])
        self.assertEqual(self.due_ml(date(2026, 12, 2))["topics"], ["Тема 1"])  # месячный срок

    def test_deck_by_topic_id_also_covers(self):
        self.d.ev("deck_ready", at("2026-11-09", 21), "ML", date="2026-11-09", topics=["t1"])
        self.assertEqual(self.due_ml(date(2026, 11, 10))["topics"], [])

    def test_skipped_evening_keeps_topic(self):
        self.assertEqual(self.due_ml(date(2026, 11, 11))["topics"], ["Тема 1"])

    def test_failed_deck_does_not_cover(self):
        self.d.ev("deck_failed", at("2026-11-09", 21), "ML", date="2026-11-09", topics=["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 10))["topics"], ["Тема 1"])

    def test_ordered_then_failed_does_not_cover(self):
        """R-14: «не собралась» — тема не потеряна, остаётся к следующей колоде."""
        self.d.ev("deck_ordered", at("2026-11-09", 19), "ML", date="2026-11-09", topics=["Тема 1"])
        self.d.ev("deck_failed", at("2026-11-09", 21), "ML", date="2026-11-09", topics=["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 10))["topics"], ["Тема 1"])
        self.d.ev("deck_ready", at("2026-11-10", 21), "ML", date="2026-11-10", topics=["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 11))["topics"], [])

    def test_same_date_deck_keeps_list_for_evening_recheck(self):
        """Задание 21:00 спрашивает ту же дату — список тот же; дубля нет: слой проверяет колоду по имени (D-23)."""
        self.d.ev("deck_ordered", at("2026-11-09", 19), "ML", date="2026-11-09", topics=["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 9))["topics"], ["Тема 1"])
        self.assertEqual(self.due_ml(date(2026, 11, 10))["topics"], [])

    def test_consolidated_and_paused_excluded(self):
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "t1", score=90)
        self.assertEqual(self.due_ml(date(2026, 12, 3))["topics"], [])
        self.d.course("ML", status="пауза")
        self.assertEqual([x["course"] for x in due(build(self.d.root), date(2026, 12, 3))], ["Логика"])


class MinitestTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()
        self.d.course("ML")
        self.d.program("ML", TOPICS)

    def tearDown(self):
        self.d.close()

    def test_first_lesson_no_minitest(self):
        m = minitest(build(self.d.root), "ML", date(2026, 11, 2))
        self.assertTrue(m["first_lesson"])
        self.assertEqual(m["topics"], [])

    def test_weak_first_then_due_limit_5(self):
        for i, tid in enumerate(["t1", "t2", "t3", "t4", "t5", "t6", "t7"]):
            self.d.lesson("ML", "2026-11-%02d" % (2 + i), [tid], passed=[tid])
        self.d.lesson("ML", "2026-11-12", ["t8"], errors=["t6"])
        m = minitest(build(self.d.root), "ML", date(2026, 11, 14), extended=False)
        self.assertEqual(m["limit"], 5)
        self.assertEqual(m["topics"][0], {"id": "t6", "title": "Тема 6", "why": "weak", "since": "2026-11-12"})
        self.assertEqual([t["id"] for t in m["topics"][1:]], ["t1", "t2", "t3", "t4"])  # самый ранний срок первым
        self.assertEqual(m["more"], 1)  # ждёт t5; t6 — уже слабое место; срок t7 — только 15-го

    def test_extended_after_break_up_to_10(self):
        for i in range(11):
            tid = "t%d" % (i + 1)
            self.d.lesson("ML", "2026-11-%02d" % (2 + i), [tid], passed=[tid])
        self.d.day("2026-11-12", "A", 0)
        m = minitest(build(self.d.root), "ML", date(2026, 11, 25))  # 13 дней перерыва
        self.assertTrue(m["extended"])
        self.assertEqual(m["limit"], 10)
        self.assertEqual(len(m["topics"]), 10)
        self.assertEqual(m["more"], 1)

    def test_extended_only_for_first_lesson_after_break(self):
        """R-4: после перерыва расширенный мини-тест — у первого урока; второй урок дня — обычный."""
        self.d.course("Логика", role="support")
        self.d.program("Логика", [("l1", "Высказывания")])
        self.d.lesson("ML", "2026-11-02", ["t1"], passed=["t1"])
        self.d.lesson("Логика", "2026-11-02", ["l1"], passed=["l1"], hour=12)
        self.d.day("2026-11-02", "A", 0)
        s = build(self.d.root)
        self.assertTrue(minitest(s, "ML", date(2026, 11, 9))["extended"])
        self.d.lesson("ML", "2026-11-09", ["t2"])
        s = build(self.d.root)
        self.assertFalse(minitest(s, "Логика", date(2026, 11, 9))["extended"])

    def test_first_lesson_regardless_of_order(self):
        """Роль записала «урок начат» до запроса мини-теста — первый урок всё равно первый."""
        self.d.ev("lesson_started", at("2026-11-02"), "ML", topics=["t1"])
        m = minitest(build(self.d.root), "ML", date(2026, 11, 2))
        self.assertTrue(m["first_lesson"])
        self.d.lesson("ML", "2026-11-02", ["t1"], passed=["t1"], hour=11)  # прошлый закрыт новым
        self.d.ev("lesson_started", at("2026-11-04"), "ML", topics=["t2"])
        m = minitest(build(self.d.root), "ML", date(2026, 11, 9), extended=False)
        self.assertFalse(m["first_lesson"])

    def test_tested_after_due_excluded(self):
        self.d.lesson("ML", "2026-11-02", ["t1"], passed=["t1"])
        self.d.lesson("ML", "2026-11-03", ["t2"], passed=["t2"])
        self.d.ev("minitest_answer", at("2026-11-10"), "ML", "t1", correct=True)
        m = minitest(build(self.d.root), "ML", date(2026, 11, 11), extended=False)
        self.assertEqual([t["id"] for t in m["topics"]], ["t2"])

    def test_consolidated_excluded(self):
        self.d.lesson("ML", "2026-11-02", ["t1"], passed=["t1"])
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "t1", score=95)
        m = minitest(build(self.d.root), "ML", date(2026, 12, 10), extended=False)
        self.assertEqual(m["topics"], [])


if __name__ == "__main__":
    unittest.main()
