"""Форматы файлов состояния и журнал (AS §6.1–6.2, §10, §12.4; D-33, D-35, D-36)."""
import json
import unittest
from pathlib import Path

from lh import journal
from lh.config import LhError, init_data
from lh.formats import (load_course, load_courses, load_profile, load_program, load_sources, parse_front_matter,
                        parse_program, render_front_matter, set_field)
from lh.state import build
from lh_fixtures import DataDir, at


class FrontMatterTest(unittest.TestCase):
    def test_round_trip_with_list(self):
        meta = {"id": "ML", "title": "Машинное обучение", "criteria": ["решаю задачи", "читаю статьи"],
                "notebook_id": ""}
        text = render_front_matter(meta, "Тело.\n")
        got, body = parse_front_matter(text)
        self.assertEqual(got["criteria"], ["решаю задачи", "читаю статьи"])
        self.assertEqual(got["title"], "Машинное обучение")
        self.assertEqual(body, "Тело.\n")

    def test_value_with_colon(self):
        meta, _ = parse_front_matter("---\ngoal: уровень: стажировка\n---\n")
        self.assertEqual(meta["goal"], "уровень: стажировка")

    def test_unclosed_header(self):
        with self.assertRaises(LhError):
            parse_front_matter("---\nid: ML\n")


class CourseProgramTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir()

    def tearDown(self):
        self.d.close()

    def test_course_fields_and_day(self):
        self.d.course("ML", role="главный", day="А")  # кириллица — тоже понимаем
        c = load_course(self.d.root / "courses" / "ML")
        self.assertEqual((c.role, c.day, c.status), ("main", "A", "идёт"))

    def test_bad_role_and_status(self):
        self.d.course("X", role="лишний")
        with self.assertRaises(LhError):
            load_course(self.d.root / "courses" / "X")
        self.d.course("Y", status="думаю")
        with self.assertRaises(LhError):
            load_course(self.d.root / "courses" / "Y")

    def test_set_field_keeps_rest(self):
        f = self.d.course("ML", criteria_note="x") / "course.md"
        set_field(f, "notebook_id", "e007ec11")
        text = f.read_text(encoding="utf-8")
        self.assertIn("notebook_id: e007ec11", text)
        self.assertIn("Описание курса.", text)
        self.assertEqual(load_course(f.parent).notebook_id, "e007ec11")
        with self.assertRaises(LhError):
            set_field(f, "плохое имя", "1")

    def test_set_field_keeps_comments_blank_lines_and_replaces_list(self):
        f = self.d.root / "c.md"
        f.write_text("---\n# комментарий\nid: ML\n\ncriteria:\n  - а\n  - б\nblock: 1\n---\nтело\n", encoding="utf-8")
        set_field(f, "criteria", "одной строкой")
        set_field(f, "notebook_id", "nb1")
        self.assertEqual(f.read_text(encoding="utf-8"),
                         "---\n# комментарий\nid: ML\n\ncriteria: одной строкой\nblock: 1\nnotebook_id: nb1\n---\nтело\n")

    def test_program_warnings_for_bad_lines_and_tie(self):
        p = parse_program("---\nversion: 1\nstatus: утверждена\n---\n- [a] A\n- b без id\n  - пояснение\n")
        self.assertEqual([t.id for t in p.topics], ["a"])
        self.assertEqual(len(p.warnings), 1)
        self.d.course("ML")
        self.d.program("ML", [("a", "A")], version=2)
        (self.d.root / "courses" / "ML" / "program_v2_copy.md").write_text(
            "---\nversion: 2\nstatus: утверждена\n---\n- [b] B\n", encoding="utf-8")
        self.assertTrue(any("две утверждённые" in w for w in build(self.d.root).warnings))

    def test_running_course_without_program_warns(self):
        self.d.course("ML")
        self.d.program("ML", [("a", "A")], status="черновик")
        self.assertTrue(any("нет утверждённой программы" in w for w in build(self.d.root).warnings))

    def test_sources_and_profile(self):
        d = self.d.course("ML")
        (d / "sources.md").write_text("Одобренные источники.\n\n## Курс Ына\ntype: видеокурс\napproved_by: оператор\n"
                                      "date: 2026-11-18\nsource_id: s1\nurl: https://example.org/a\n\n## Книга\n"
                                      "type: книга\n", encoding="utf-8")
        src = load_sources(d)
        self.assertEqual([(s.title, s.type, s.source_id) for s in src], [("Курс Ына", "видеокурс", "s1"),
                                                                         ("Книга", "книга", "")])
        self.assertEqual(src[0].url, "https://example.org/a")
        self.assertEqual(load_sources(self.d.root / "courses" / "нет"), [])
        (self.d.root / "profile.md").write_text("---\ninterests:\n  - ML\n  - шахматы\n---\n## Цены\nphrase: модель цен\n"
                                                "practice: да\n\n## Личное\nphrase: дневник\npractice: нет\n",
                                                encoding="utf-8")
        prof = load_profile(self.d.root)
        self.assertEqual(prof.interests, ["ML", "шахматы"])
        self.assertEqual([(p.title, p.practice) for p in prof.projects], [("Цены", True), ("Личное", False)])

    def test_program_topics_marks_and_active_version(self):
        self.d.course("ML")
        self.d.program("ML", [("gd", "Градиентный спуск"), ("py", "Python для ML"), ("reg", "Регуляризация")],
                       version=1, marks={"py": "(вводная)", "reg": "(урезана)"})
        self.d.program("ML", [("gd", "Градиентный спуск 2")], version=2, status="черновик")
        p = load_program(self.d.root / "courses" / "ML")
        self.assertEqual(p.version, 1)  # черновик v2 не действует
        self.assertEqual([t.id for t in p.topics], ["gd", "py", "reg"])
        self.assertTrue(p.topic("py").intro and p.topic("reg").cut)
        self.assertEqual(p.topic("reg").title, "Регуляризация")
        self.assertEqual(p.checkpoints, ["Контрольная точка: мини-проект"])

    def test_duplicate_topic_rejected(self):
        with self.assertRaises(LhError):
            parse_program("---\nversion: 1\nstatus: утверждена\n---\n- [a] A\n- [a] B\n")

    def test_load_courses(self):
        self.d.course("ML")
        self.d.course("Логика", role="support")
        self.assertEqual(sorted(load_courses(self.d.root)), ["ML", "Логика"])


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir("laptop")

    def tearDown(self):
        self.d.close()

    def test_format_line_and_event(self):
        self.d.ev("topic_passed", at("2026-11-18"), "ML", "gd")
        f = self.d.root / "journal" / "laptop" / "2026-11.jsonl"
        lines = f.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[0]), {"format": 1})
        ev = json.loads(lines[1])
        self.assertEqual((ev["type"], ev["course"], ev["topic"], ev["machine"]), ("topic_passed", "ML", "gd", "laptop"))
        self.assertEqual(ev["ts"], "2026-11-18T10:00:00+03:00")

    def test_no_machine_refuses(self):
        (self.d.root / ".machine").unlink()
        with self.assertRaises(LhError) as cm:
            self.d.ev("day_completed", at("2026-11-18"))
        self.assertIn(".machine", cm.exception.message_ru)

    def test_validation(self):
        with self.assertRaises(LhError):
            self.d.ev("какое-то", at("2026-11-18"))
        with self.assertRaises(LhError):
            self.d.ev("minitest_answer", at("2026-11-18"), "ML", "gd")  # нет correct
        with self.assertRaises(LhError):
            self.d.ev("day_started", at("2026-11-18"), queue_pos=0, kind="C")
        self.d.ev("lesson_started", at("2026-11-18"), "ML", topics=["gd"])  # новое событие D-35
        self.d.ev("lesson_closed", at("2026-11-18", 11), "ML")

    def test_broken_line_skipped_with_warning_and_next_write_ok(self):
        self.d.ev("topic_passed", at("2026-11-18"), "ML", "gd")
        f = self.d.root / "journal" / "laptop" / "2026-11.jsonl"
        with f.open("a", encoding="utf-8") as fh:
            fh.write('{"ts": "2026-11-18T11:00:00+03:00", "type": "topic_pa')  # оборванная строка
        self.d.ev("topic_passed", at("2026-11-18", 12), "ML", "reg")
        events, warnings = journal.read_all(self.d.root)
        self.assertEqual([e.topic for e in events], ["gd", "reg"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("2026-11.jsonl:3", warnings[0])

    def test_two_machines_merged_by_time(self):
        self.d.ev("topic_passed", at("2026-11-18", 12), "ML", "b")
        self.d.use("pc")
        self.d.ev("topic_passed", at("2026-11-18", 11), "ML", "a")
        events, _ = journal.read_all(self.d.root)
        self.assertEqual([(e.topic, e.machine) for e in events], [("a", "pc"), ("b", "laptop")])

    def test_unknown_format_version(self):
        f = self.d.root / "journal" / "pc" / "2026-11.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text('{"format": 2}\n', encoding="utf-8")
        with self.assertRaises(LhError):
            journal.read_all(self.d.root)


class InitTest(unittest.TestCase):
    def test_init_skeleton(self):
        import shutil
        import tempfile

        root = Path(tempfile.mkdtemp()) / "data"
        try:
            r = init_data(root, "laptop")
            self.assertEqual((root / ".gitattributes").read_text(encoding="utf-8"), "* text=auto eol=lf\n")
            self.assertEqual((root / ".gitignore").read_text(encoding="utf-8"), ".machine\n")
            self.assertTrue((root / "courses").is_dir() and (root / "journal").is_dir())
            self.assertEqual(r["machine"], "laptop")
            prof = load_profile(root)  # пустой образец профиля разбирается
            self.assertEqual((prof.interests, prof.projects), ([], []))
            r2 = init_data(root)
            self.assertEqual(r2["created"], [])
            with self.assertRaises(LhError):
                init_data(root, "ноут с пробелом")
        finally:
            shutil.rmtree(root.parent, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
