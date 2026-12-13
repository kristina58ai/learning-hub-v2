"""Итоговый проект: файл события пишется один раз, номер не меняется, раньше сданный собирается по журналу."""
import unittest
from pathlib import Path

from lh import cli, journal, projects
from lh.config import LhError
from lh.formats import render_front_matter
from lh_fixtures import DataDir, at


def fields(**extra):
    base = dict(phrase="Собрал очередь дней", tags=["очередь", "повтор"],
                link="courses/ML/projects/1.md", paragraph="Очередь считается из журнала, без ручных дат.",
                paragraph_by="написано оператором")
    base.update(extra)
    return base


class Projects(unittest.TestCase):
    def setUp(self):
        self.data = DataDir()
        self.data.course("ML")

    def tearDown(self):
        self.data.close()

    def test_pass_writes_event_once(self):
        opened = projects.open_project(self.data.root, "ML", **fields())
        first = projects.pass_project(self.data.root, "ML", opened["number"])
        event = Path(self.data.root) / "courses" / "ML" / "projects" / "1.event.md"
        text = event.read_text(encoding="utf-8")
        again = projects.pass_project(self.data.root, "ML", opened["number"])
        self.assertEqual(event.read_text(encoding="utf-8"), text)
        self.assertEqual(again["event_id"], first["event_id"])
        self.assertIn(first["event_id"], text)
        self.assertIn("type: изучено", text)
        self.assertIn("level: можно хабам", text)
        handed = [ev for ev in journal.read_all(self.data.root)[0] if ev.type == "final_project"]
        self.assertEqual(len(handed), 1)

    def test_missing_fields_do_not_pass(self):
        folder = self.data.root / "courses" / "ML" / "projects"
        folder.mkdir()
        (folder / "1.md").write_text(render_front_matter({"status": "назначен", "phrase": ""}), encoding="utf-8")
        with self.assertRaises(LhError):
            projects.pass_project(self.data.root, "ML", 1)
        self.assertFalse((folder / "1.event.md").exists())

    def test_earlier_pass_uses_journal_time(self):
        opened = projects.open_project(self.data.root, "ML", **fields())
        record = self.data.root / "courses" / "ML" / "projects" / "1.md"
        text = record.read_text(encoding="utf-8").replace("status: назначен", "status: сдан")
        record.write_text(text, encoding="utf-8")
        when = at("2026-10-01", 12, 30)
        self.data.ev("final_project", when, "ML", status="сдан", number=opened["number"])
        made = projects.assemble_pending(self.data.root)
        self.assertEqual(made, [1])
        event = (self.data.root / "courses" / "ML" / "projects" / "1.event.md").read_text(encoding="utf-8")
        self.assertIn("time: 2026-10-01T12:30:00+03:00", event)
        again = projects.assemble_pending(self.data.root)
        self.assertEqual(again, [])
        self.assertEqual((self.data.root / "courses" / "ML" / "projects" / "1.event.md").read_text(encoding="utf-8"),
                         event)

    def test_notebook_hostname_is_laptop(self):
        self.data.use("desktop-f0kal6i")
        opened = projects.open_project(self.data.root, "ML", **fields())
        projects.pass_project(self.data.root, "ML", opened["number"])
        event = (self.data.root / "courses" / "ML" / "projects" / "1.event.md").read_text(encoding="utf-8")
        self.assertIn("machine: laptop", event)
        self.assertIn("_laptop_", event)

    def test_cli_open_and_pass(self):
        code = cli.main(["project", "open", "--course", "ML", "--phrase", "Собрал очередь дней",
                         "--tags", "очередь, повтор", "--link", "courses/ML/projects/1.md",
                         "--paragraph", "Очередь считается из журнала, без ручных дат."])
        self.assertEqual(code, 0)
        code = cli.main(["project", "pass", "--course", "ML", "--number", "1"])
        self.assertEqual(code, 0)
        event = self.data.root / "courses" / "ML" / "projects" / "1.event.md"
        self.assertIn("id:", event.read_text(encoding="utf-8"))

    def test_block_close_does_not_write_an_event(self):
        self.data.ev("block_closed", at("2026-11-01"), "ML")
        self.assertEqual(list((self.data.root / "courses" / "ML").glob("projects/*.event.md")), [])
