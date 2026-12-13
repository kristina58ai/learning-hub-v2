"""Шаги ленты в ролях: сводка и «взято» у Учителя, сдача и календарь у Методиста, ручной отдачи нет."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Roles(unittest.TestCase):
    def setUp(self):
        self.teacher = (ROOT / "roles" / "teacher.md").read_text(encoding="utf-8")
        self.methodist = (ROOT / "roles" / "methodist.md").read_text(encoding="utf-8")

    def test_teacher_takes_and_methodist_does_not_announce(self):
        self.assertIn("feed_warnings", self.teacher)
        self.assertIn("feed_take", self.teacher)
        self.assertIn("feed_warnings", self.methodist)
        self.assertIn("feed_calendar", self.methodist)
        self.assertIn("lh project pass", self.methodist)
        self.assertNotIn("feed_announce", self.teacher)
        self.assertNotIn("feed_announce", self.methodist)
        self.assertIn("Отметок «взято» не ставлю", self.methodist)
