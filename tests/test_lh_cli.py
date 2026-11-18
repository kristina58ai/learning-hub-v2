"""Команда lh (AS §7.4; D-28, D-36): today, minitest, record, due, status, set, init."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from lh import cli
from lh_fixtures import DataDir, at

TOPICS = [("gd", "Градиентный спуск"), ("lr", "Линейная регрессия"), ("reg", "Регуляризация")]


def call(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(argv))
    return code, json.loads(out.getvalue())


class CliTest(unittest.TestCase):
    def setUp(self):
        self.d = DataDir("laptop")
        self.d.course("ML", role="main", day="A")
        self.d.course("Логика", role="support", day="A")
        self.d.program("ML", TOPICS)

    def tearDown(self):
        self.d.close()

    def test_today_first_day(self):
        code, r = call("today", "--date", "2026-11-02")
        self.assertEqual(code, 0)
        d = r["data"]
        self.assertEqual((d["kind"], d["kind_ru"], d["queue_pos"]), ("A", "день А", 0))
        ml = d["courses"][0]
        self.assertEqual(ml["id"], "ML")
        self.assertTrue(ml["minitest"]["first_lesson"])
        self.assertEqual([t["id"] for t in ml["next_topics"]], ["gd", "lr"])
        self.assertFalse(d["extended_minitest"])

    def test_record_and_today_after_lesson(self):
        for argv in (["record", "day_started", "--data", '{"queue_pos": 0, "kind": "A"}', "--ts", "2026-11-02T09:00:00+03:00"],
                     ["record", "lesson_started", "--course", "ML", "--data", '{"topics": ["gd"]}', "--ts", "2026-11-02T10:00:00+03:00"],
                     ["record", "topic_passed", "--course", "ML", "--topic", "gd", "--ts", "2026-11-02T10:40:00+03:00"],
                     ["record", "lesson_closed", "--course", "ML", "--ts", "2026-11-02T10:50:00+03:00"],
                     ["record", "day_completed", "--ts", "2026-11-02T20:00:00+03:00"]):
            code, r = call(*argv)
            self.assertEqual(code, 0, r)
        code, r = call("today", "--date", "2026-11-09")
        d = r["data"]
        self.assertEqual((d["kind"], d["queue_pos"]), ("B", 1))
        self.assertEqual(d["courses"], [])  # курсов дня Б нет
        code, r = call("minitest", "ML", "--date", "2026-11-09")
        self.assertEqual([t["id"] for t in r["data"]["topics"]], ["gd"])

    def test_record_errors(self):
        code, r = call("record", "topic_passed", "--course", "ML")
        self.assertEqual((code, r["error"]["kind"]), (1, "input"))
        code, r = call("record", "lesson_started", "--course", "ML", "--data", "{не json")
        self.assertEqual(code, 1)
        self.assertIn("--data", r["error"]["message_ru"])
        code, r = call("record", "что-то")
        self.assertIn("Неизвестный тип", r["error"]["message_ru"])

    def test_due_contract(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        code, r = call("due", "2026-11-09", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(r["data"][0], {"course": "ML", "topics": ["Градиентный спуск"], "topic_ids": ["gd"]})

    def test_status(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        self.d.lesson("ML", "2026-11-04", ["lr"], errors=["gd"])
        code, r = call("status", "ML", "--date", "2026-11-05")
        d = r["data"]
        self.assertEqual(d["progress"], {"done": 1, "total": 3})
        self.assertEqual(d["weak"][0]["id"], "gd")
        self.assertEqual(d["lessons"], 2)
        self.assertEqual(d["topics_by_state"]["weak"], ["gd"])

    def test_set_notebook_id(self):
        code, r = call("set", "ML", "notebook_id", "e007ec11-ca71")
        self.assertEqual(code, 0, r)
        text = (self.d.root / "courses" / "ML" / "course.md").read_text(encoding="utf-8")
        self.assertIn("notebook_id: e007ec11-ca71", text)
        code, r = call("today", "--date", "2026-11-02")
        self.assertEqual(r["data"]["courses"][0]["notebook_id"], "e007ec11-ca71")

    def test_unknown_course(self):
        code, r = call("status", "Нет")
        self.assertEqual((code, r["error"]["kind"]), (1, "data"))
        self.assertIn("ML", r["error"]["message_ru"])

    def test_bad_date(self):
        code, r = call("today", "--date", "18.11.2026")
        self.assertEqual(r["error"]["kind"], "input")

    def test_bad_ts_is_input_error(self):
        code, r = call("record", "day_completed", "--ts", "вчера")
        self.assertEqual((code, r["error"]["kind"]), (1, "input"))

    def test_garbage_journal_lines_still_json(self):
        folder = self.d.root / "journal" / "laptop"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "2026-11.jsonl").write_text(
            'null\n{"ts": 123, "type": "day_started"}\n{"ts": "2026-11-02T10:00:00+03:00", "type": "delayed_test", '
            '"course": "ML", "topic": "gd", "data": {"score": null}}\n[1, 2]\n', encoding="utf-8")
        code, r = call("today", "--date", "2026-11-03")
        self.assertEqual(code, 0, r)
        self.assertGreaterEqual(len(r["data"]["warnings"]), 3)

    def test_selfcheck_day_pool_and_practice_projects(self):
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])
        self.d.ev("delayed_test", at("2026-12-02"), "ML", "gd", score=90)  # закреплена
        self.d.lesson("ML", "2026-12-03", ["lr"], passed=["lr"])
        for i, kind in enumerate(("A", "B", "A", "B", "A", "B")):
            self.d.day("2026-12-%02d" % (4 + i), kind, i)
        (self.d.root / "profile.md").write_text("---\ninterests:\n---\n## Цены\nphrase: модель цен\npractice: да\n",
                                                encoding="utf-8")
        code, r = call("today", "--date", "2026-12-11")
        d = r["data"]
        self.assertEqual(d["kind"], "check")
        ml = next(c for c in d["courses"] if c["id"] == "ML")
        # давно не проверенные — первыми: gd — отложенный тест 12-02, lr — пройдена 12-03
        self.assertEqual(ml["selfcheck_pool"], [
            {"id": "gd", "title": "Градиентный спуск", "state": "consolidated", "last_checked": "2026-12-02"},
            {"id": "lr", "title": "Линейная регрессия", "state": "review", "last_checked": "2026-12-03"}])
        self.assertEqual(d["practice_projects"], [{"title": "Цены", "phrase": "модель цен"}])

    def test_returned_cut_topic_in_next_topics(self):
        self.d.ev("entry_test_done", at("2026-11-01"), "ML", level="высокий", added=[], cut=["gd"])
        self.d.lesson("ML", "2026-11-02", ["lr"], errors=["gd"])
        code, r = call("today", "--date", "2026-11-03")
        ml = r["data"]["courses"][0]
        self.assertEqual([(t["id"], t["returned"]) for t in ml["next_topics"]], [("gd", True), ("lr", False)])

    def test_status_lists_sources(self):
        (self.d.root / "courses" / "ML" / "sources.md").write_text("## Курс Ына\ntype: видеокурс\n", encoding="utf-8")
        code, r = call("status", "ML")
        self.assertEqual(r["data"]["sources"][0]["title"], "Курс Ына")

    def test_usage_error_exit_2(self):
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            cli.main(["минитест"])
        self.assertEqual(cm.exception.code, 2)


class CliInitTest(unittest.TestCase):
    def test_init_and_no_data_dir(self):
        tmp = Path(tempfile.mkdtemp())
        old = os.environ.get("LH_DATA")
        try:
            os.environ.pop("LH_DATA", None)
            code, r = call("today")
            self.assertEqual((code, r["error"]["kind"]), (1, "data"))
            os.environ["LH_DATA"] = str(tmp / "data")
            code, r = call("init", "--machine", "pc")
            self.assertEqual(code, 0, r)
            self.assertEqual(r["data"]["machine"], "pc")
            code, r = call("today")
            self.assertEqual(code, 0, r)
            self.assertEqual(r["data"]["courses"], [])
        finally:
            if old is None:
                os.environ.pop("LH_DATA", None)
            else:
                os.environ["LH_DATA"] = old
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
