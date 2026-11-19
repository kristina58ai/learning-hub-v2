"""Вечернее задание (setup/evening.py): порядок вызовов, события колоды, материалы, синхронизация — с подменой."""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import evening  # noqa: E402

DAY = dt.date(2026, 11, 18)


def ok(data):
    return {"ok": True, "data": data}


def fail(kind, msg="сбой", retry=False):
    return {"ok": False, "error": {"kind": kind, "message_ru": msg, "retry": retry}}


class FakeHub:
    """Ответы слоя и lh по префиксу команды; deck отвечает по очереди из списка."""

    def __init__(self, due=None, decks=None, today=None, pull=None, push=None, materials=None):
        self.calls = []
        self.due = due if due is not None else ok([
            {"course": "ml", "topics": ["Градиентный спуск"], "topic_ids": ["gd"]},
            {"course": "logic", "topics": [], "topic_ids": []}])
        self.decks = list(decks or [])
        self.today = today if today is not None else ok({"courses": [
            {"id": "econ", "notebook_id": "nb-econ", "next_topics": [{"id": "el", "title": "Эластичность"}]}]})
        self.pull = pull or ok({"status": "up_to_date"})
        self.push = list(push or [ok({"status": "pushed"})])
        self.materials = materials or ok({"status": "ordered"})

    def __call__(self, args):
        self.calls.append(args)
        mod, cmd = args[0], args[1]
        if (mod, cmd) == ("lh_nlm", "sync_pull"):
            return self.pull
        if (mod, cmd) == ("lh_nlm", "sync_push"):
            return self.push.pop(0) if len(self.push) > 1 else self.push[0]
        if (mod, cmd) == ("lh", "due"):
            return self.due
        if (mod, cmd) == ("lh_nlm", "deck"):
            due_file = Path(args[args.index("--due-file") + 1])
            self.last_due_file = json.loads(due_file.read_text(encoding="utf-8"))
            return self.decks.pop(0) if self.decks else ok({"status": "ready", "decks": [
                {"course": "ml", "status": "ready"}]})
        if (mod, cmd) == ("lh", "record"):
            return ok({"type": args[2]})
        if (mod, cmd) == ("lh", "today"):
            return self.today
        if (mod, cmd) == ("lh_nlm", "materials"):
            return self.materials
        raise AssertionError(f"неожиданный вызов {args}")

    def records(self):
        return [(a[2], a[a.index("--course") + 1], json.loads(a[a.index("--data") + 1])) for a in self.calls
                if a[:2] == ["lh", "record"]]


class EveningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = {"t": 0.0}

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, hub, wait=120.0):
        return evening.run_evening(hub, DAY, wait, sleep=lambda s: self.clock.__setitem__("t", self.clock["t"] + s),
                                   clock=lambda: self.clock["t"], due_dir=Path(self.tmp.name))

    def test_order_wait_ready_materials_sync(self):
        hub = FakeHub(decks=[ok({"status": "ordered", "decks": [{"course": "ml", "status": "ordered"}]}),
                             ok({"status": "in_progress", "decks": [{"course": "ml", "status": "in_progress"}]}),
                             ok({"status": "ready", "decks": [{"course": "ml", "status": "ready"}]})])
        report = self.run_with(hub)
        self.assertEqual(report["errors"], [])
        self.assertEqual(hub.calls[0], ["lh_nlm", "sync_pull"])
        self.assertEqual(hub.calls[-1], ["lh_nlm", "sync_push"])
        self.assertEqual(hub.last_due_file, [{"course": "ml", "topics": ["Градиентный спуск"]}])
        self.assertEqual(hub.records(), [("deck_ordered", "ml", {"date": "2026-11-18", "topics": ["gd"]}),
                                         ("deck_ready", "ml", {"date": "2026-11-18", "topics": ["gd"]})])
        self.assertIn(["lh", "today", "--date", "2026-11-19"], hub.calls)
        self.assertIn(["lh_nlm", "materials", "econ", "Эластичность"], hub.calls)
        self.assertEqual(report["materials"], [{"course": "econ", "topic": "Эластичность", "status": "ordered"}])
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [], "временный список тем удаляется")

    def test_already_ready_deck_records_ready_only(self):
        hub = FakeHub()
        self.run_with(hub)
        self.assertEqual([r[0] for r in hub.records()], ["deck_ready"])

    def test_not_ready_in_time_stays_ordered(self):
        building = ok({"status": "in_progress", "decks": [{"course": "ml", "status": "in_progress"}]})
        hub = FakeHub(decks=[ok({"status": "ordered", "decks": [{"course": "ml", "status": "ordered"}]})]
                      + [building] * 10)
        report = self.run_with(hub, wait=60.0)
        self.assertEqual([r[0] for r in hub.records()], ["deck_ordered"])
        self.assertIn({"deck": {"ready": [], "not_ready": ["ml"], "no_notebook": []}}, report["steps"])

    def test_deck_failure_records_failed_and_continues(self):
        hub = FakeHub(decks=[fail("vpn", "включи VPN", retry=True)])
        report = self.run_with(hub)
        self.assertEqual(hub.records(), [("deck_failed", "ml", {"date": "2026-11-18", "topics": ["gd"]})])
        self.assertTrue(any("deck: vpn" in e for e in report["errors"]))
        self.assertIn(["lh_nlm", "sync_push"], hub.calls)

    def test_deck_failure_keeps_deck_already_recorded_by_chat(self):
        data = Path(self.tmp.name) / "data"
        month = data / "journal" / "desktop-f0kal6i" / "2026-11.jsonl"
        month.parent.mkdir(parents=True)
        month.write_text('{"format": 1}\n'
                         + json.dumps({"ts": "2026-11-18T19:00:00+03:00", "machine": "desktop-f0kal6i", "type": "deck_ready",
                                       "course": "ml", "data": {"date": "2026-11-18", "topics": ["gd"]}}) + "\n"
                         + "{оборванная строка\n", encoding="utf-8")
        hub = FakeHub(decks=[fail("vpn", "включи VPN", retry=True)])
        report = evening.run_evening(hub, DAY, 0, sleep=lambda s: None, clock=lambda: 0.0, due_dir=Path(self.tmp.name),
                                     data=data)
        self.assertEqual(hub.records(), [])
        self.assertIn({"deck_failed_skipped": "ml"}, report["steps"])
        self.assertFalse(evening.deck_recorded(data, "ml", "2026-11-19"))
        self.assertFalse(evening.deck_recorded(data, "logic", "2026-11-18"))
        self.assertFalse(evening.deck_recorded(None, "ml", "2026-11-18"))

    def test_diverged_data_stops_before_ordering(self):
        hub = FakeHub(pull=fail("sync", "Данные разошлись"))
        report = self.run_with(hub)
        self.assertEqual(hub.calls, [["lh_nlm", "sync_pull"]])
        self.assertTrue(report["errors"][0].startswith("синхронизация не прошла"))
        self.assertIn("Данные разошлись", report["errors"][0])

    def write_journal(self, *events):
        data = Path(self.tmp.name) / "data"
        month = data / "journal" / "desktop-f0kal6i" / "2026-11.jsonl"
        month.parent.mkdir(parents=True, exist_ok=True)
        month.write_text('{"format": 1}\n' + "".join(
            json.dumps({"ts": "2026-11-18T19:00:00+05:00", "machine": "desktop-f0kal6i", "type": t, "course": "ml",
                        "data": {"date": "2026-11-18", "topics": ["gd"]}}) + "\n" for t in events), encoding="utf-8")
        return data

    def run_on(self, hub, data):
        return evening.run_evening(hub, DAY, 0, sleep=lambda s: None, clock=lambda: 0.0, due_dir=Path(self.tmp.name),
                                   data=data)

    def test_in_progress_without_record_writes_ordered(self):
        building = ok({"status": "in_progress", "decks": [{"course": "ml", "status": "in_progress"}]})
        hub = FakeHub(decks=[building])
        self.run_on(hub, self.write_journal())
        self.assertEqual(hub.records(), [("deck_ordered", "ml", {"date": "2026-11-18", "topics": ["gd"]})])

    def test_in_progress_already_ordered_by_chat_writes_nothing(self):
        building = ok({"status": "in_progress", "decks": [{"course": "ml", "status": "in_progress"}]})
        hub = FakeHub(decks=[building])
        self.run_on(hub, self.write_journal("deck_ordered"))
        self.assertEqual(hub.records(), [])

    def test_ready_already_recorded_by_chat_is_not_repeated(self):
        hub = FakeHub()
        report = self.run_on(hub, self.write_journal("deck_ordered", "deck_ready"))
        self.assertEqual(hub.records(), [])
        self.assertIn({"deck_ready_skipped": "ml"}, report["steps"])
        self.assertTrue(evening.deck_recorded(self.write_journal("deck_ordered"), "ml", "2026-11-18"))
        self.assertFalse(evening.deck_recorded(self.write_journal("deck_ordered"), "ml", "2026-11-18", ("deck_ready",)))

    def test_github_offline_does_not_stop(self):
        hub = FakeHub(pull=fail("sync", "Нет связи с GitHub", retry=True))
        self.run_with(hub)
        self.assertIn(["lh", "due", "2026-11-18"], [c[:3] for c in hub.calls])

    def test_nothing_due_skips_deck(self):
        hub = FakeHub(due=ok([{"course": "ml", "topics": [], "topic_ids": []}]))
        self.run_with(hub)
        self.assertFalse(any(c[:2] == ["lh_nlm", "deck"] for c in hub.calls))

    def test_push_rejected_pulls_and_retries_once(self):
        hub = FakeHub(push=[fail("sync", "На GitHub есть новые данные — сначала sync_pull"), ok({"status": "pushed"})])
        report = self.run_with(hub)
        tail = hub.calls[-3:]
        self.assertEqual(tail, [["lh_nlm", "sync_push"], ["lh_nlm", "sync_pull"], ["lh_nlm", "sync_push"]])
        self.assertEqual(report["errors"], [])

    def test_course_without_notebook_not_awaited_no_events(self):
        """D-51: у курса нет блокнота — колода не заказана, ждать нечего, событий колоды нет."""
        hub = FakeHub(
            due=ok([{"course": "ml", "topics": ["Градиентный спуск"], "topic_ids": ["gd"]},
                    {"course": "econ", "topics": ["Спрос"], "topic_ids": ["dem"]}]),
            decks=[ok({"status": "ordered", "decks": [{"course": "ml", "status": "ordered"},
                                                      {"course": "econ", "status": "no_notebook"}]}),
                   ok({"status": "ready", "decks": [{"course": "ml", "status": "ready"},
                                                    {"course": "econ", "status": "no_notebook"}]})])
        report = self.run_with(hub)
        self.assertEqual(report["errors"], [])
        self.assertEqual([(r[0], r[1]) for r in hub.records()], [("deck_ordered", "ml"), ("deck_ready", "ml")])
        self.assertIn({"deck": {"ready": ["ml"], "not_ready": [], "no_notebook": ["econ"]}}, report["steps"])
        self.assertEqual(sum(1 for c in hub.calls if c[:2] == ["lh_nlm", "deck"]), 2)  # один опрос — до готовности ml

    def test_only_course_without_notebook_no_wait(self):
        hub = FakeHub(due=ok([{"course": "econ", "topics": ["Спрос"], "topic_ids": ["dem"]}]),
                      decks=[ok({"status": "no_notebook", "decks": [{"course": "econ", "status": "no_notebook"}]})])
        report = self.run_with(hub)
        self.assertEqual(hub.records(), [])
        self.assertEqual(sum(1 for c in hub.calls if c[:2] == ["lh_nlm", "deck"]), 1)
        self.assertEqual(self.clock["t"], 0.0)  # без ожидания готовности

    def test_materials_skipped_for_course_without_notebook(self):
        hub = FakeHub(today=ok({"courses": [
            {"id": "econ", "notebook_id": None, "next_topics": [{"id": "dem", "title": "Спрос"}]},
            {"id": "ml", "notebook_id": "nb-ml", "next_topics": [{"id": "gd", "title": "Градиентный спуск"}]}]}))
        report = self.run_with(hub)
        self.assertEqual(report["errors"], [])
        self.assertNotIn(["lh_nlm", "materials", "econ", "Спрос"], hub.calls)
        self.assertIn(["lh_nlm", "materials", "ml", "Градиентный спуск"], hub.calls)
        self.assertEqual(report["materials"][0], {"course": "econ", "topic": "Спрос", "status": "no_notebook"})


if __name__ == "__main__":
    unittest.main()
