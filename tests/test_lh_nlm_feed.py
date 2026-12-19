"""Переходник ленты: нет команды, чтение ответа, отказ private не попадает в журнал."""
import asyncio
import json
import os
import subprocess
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from lh_nlm import feed
from lh_nlm.commands import Layer

CAPS = ["summary-hub", "take", "untake", "announce-hub", "names-private", "calendar-entry-hub"]
MARKER = "ИмяПроектаКоторогоНет"


def envelope(ok=True, data=None, warnings=None, kind="", message=""):
    out = {"ok": ok, "warnings": warnings or [], "version": "0.5.0", "capabilities": list(CAPS)}
    if data is not None:
        out["data"] = data
    if not ok:
        out["error"] = {"kind": kind, "message": message}
    return out


class FeedCall(unittest.TestCase):
    def setUp(self):
        self.saved = os.environ.get(feed.ENV)
        self.notes = []
        self._note = feed._note
        feed._note = self.notes.append

    def tearDown(self):
        feed._note = self._note
        if self.saved is None:
            os.environ.pop(feed.ENV, None)
        else:
            os.environ[feed.ENV] = self.saved

    def runner(self, payload):
        def run(cmd, timeout):
            self.last_cmd = list(cmd)
            self.last_timeout = timeout
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload, ensure_ascii=False), "")
        return run

    def test_missing_variable_is_unavailable(self):
        os.environ.pop(feed.ENV, None)
        with self.assertRaises(feed.FeedDown) as caught:
            feed.call(["summary", "--hub", "learning-hub"], 10)
        self.assertIn("LH_FEED_CMD", caught.exception.message_ru)
        self.assertNotIn(MARKER, caught.exception.message_ru)

    def test_fake_command_is_read(self):
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        reply = feed.call(["summary", "--hub", "learning-hub"], 10, self.runner(
            envelope(data={"events": [{"id": "e1"}]}, warnings=["⚠ код отстал"])))
        self.assertEqual(reply.data["events"][0]["id"], "e1")
        self.assertEqual(reply.warnings, ["⚠ код отстал"])
        self.assertEqual(self.last_cmd[-1], "--json")
        self.assertIn("--hub", self.last_cmd)
        self.assertIn("learning-hub", self.last_cmd)

    def test_private_is_not_logged(self):
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        payload = envelope(ok=False, kind="private", message=f"проект {MARKER} скрыт")
        with self.assertRaises(feed.FeedPrivate):
            feed.call(["take", "--hub", "learning-hub"], 15, self.runner(payload))
        joined = "\n".join(self.notes)
        self.assertNotIn(MARKER, joined)
        self.assertNotIn(MARKER, str(feed.FeedPrivate()))
        self.assertIn("private", joined)

    def test_old_code_names_the_missing_capability(self):
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        short = envelope()
        short["capabilities"] = ["summary"]
        with self.assertRaises(feed.FeedDown) as caught:
            feed.summary(self.runner(short))
        self.assertIn("take", caught.exception.message_ru)
        self.assertNotIn(MARKER, caught.exception.message_ru)


class Summary(unittest.TestCase):
    def test_events_and_warnings(self):
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        payload = envelope(data={"events": [{"id": "e1", "phrase": "закрыли этаж"}]},
                           warnings=["⚠ код отстал — git pull"])

        def runner(cmd, timeout):
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload, ensure_ascii=False), "")

        saved = feed._spawn
        feed._spawn = runner
        try:
            result = asyncio.run(Layer(lambda: None).feed_summary())
        finally:
            feed._spawn = saved
            os.environ.pop(feed.ENV, None)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["events"][0]["id"], "e1")
        self.assertEqual(result["data"]["warnings"], ["⚠ код отстал — git pull"])


class Studied(unittest.TestCase):
    def setUp(self):
        from lh_fixtures import DataDir

        self.data = DataDir()
        self.data.course("ML")
        self.old_cmd = os.environ.get(feed.ENV)
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        self.spawn = feed._spawn
        self.calls = []

    def tearDown(self):
        feed._spawn = self.spawn
        if self.old_cmd is None:
            os.environ.pop(feed.ENV, None)
        else:
            os.environ[feed.ENV] = self.old_cmd
        self.data.close()

    def runner(self, names):
        def run(cmd, timeout):
            self.calls.append(list(cmd))
            if "names" in cmd:
                payload = envelope(data={"names": names})
            else:
                payload = envelope(data={"id": "sent"})
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload, ensure_ascii=False), "")
        return run

    def test_announce_once_and_a_private_title_stays(self):
        from lh import projects
        from lh_nlm import commands as commands_mod

        opened = projects.open_project(
            self.data.root, "ML", phrase="Собрал очередь дней", tags=["очередь", "повтор"],
            link="courses/ML/projects/1.md", paragraph="Очередь считается из журнала.",
            paragraph_by="написано оператором")
        projects.pass_project(self.data.root, "ML", opened["number"])
        event = self.data.root / "courses" / "ML" / "projects" / "1.event.md"
        before = event.read_text(encoding="utf-8")
        feed._spawn = self.runner([])
        saved_push = commands_mod.sync_mod.push
        commands_mod.sync_mod.push = lambda: {"status": "pushed"}
        try:
            first = asyncio.run(Layer(lambda: None).sync_push())
            second = asyncio.run(Layer(lambda: None).sync_push())
            self.assertEqual(event.read_text(encoding="utf-8"), before)
            announces = [cmd for cmd in self.calls if "announce" in cmd]
            self.assertEqual(len(announces), 1)
            self.assertEqual(first["data"]["studied"]["sent"], 1)
            self.assertEqual(second["data"]["studied"]["sent"], 0)

            record = self.data.root / "courses" / "ML" / "projects" / "1.md"
            record.write_text(record.read_text(encoding="utf-8").replace("handed: да", "handed: нет"),
                              encoding="utf-8")
            event.write_text(before.replace("Собрал очередь дней", MARKER), encoding="utf-8")
            self.calls.clear()
            feed._spawn = self.runner([MARKER])
            hidden = asyncio.run(Layer(lambda: None).sync_push())
        finally:
            commands_mod.sync_mod.push = saved_push
        self.assertEqual([cmd for cmd in self.calls if "announce" in cmd], [])
        self.assertEqual(hidden["data"]["studied"]["held"], 1)
        self.assertNotIn(MARKER, json.dumps(hidden, ensure_ascii=False))
        self.assertEqual(event.read_text(encoding="utf-8"), before.replace("Собрал очередь дней", MARKER))


class Calendar(unittest.TestCase):
    def setUp(self):
        from lh_fixtures import DataDir

        self.data = DataDir()
        self.data.course("ML")
        self.old_cmd = os.environ.get(feed.ENV)
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        self.spawn = feed._spawn
        self.calls = []

    def tearDown(self):
        feed._spawn = self.spawn
        if self.old_cmd is None:
            os.environ.pop(feed.ENV, None)
        else:
            os.environ[feed.ENV] = self.old_cmd
        self.data.close()

    def runner(self, names):
        def run(cmd, timeout):
            self.calls.append(list(cmd))
            if "names" in cmd:
                payload = envelope(data={"names": names})
            else:
                payload = envelope(data={"key": "gornilo-abc", "summary": cmd[cmd.index("--title") + 1],
                                        "date": cmd[cmd.index("--date") + 1]})
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload, ensure_ascii=False), "")
        return run

    def test_two_kinds_one_day_and_a_private_title(self):
        feed._spawn = self.runner([])
        layer = Layer(lambda: None)
        deadline = asyncio.run(layer.feed_calendar("ML", "срок", "2026-12-01", "Сдать проект очереди"))
        again = asyncio.run(layer.feed_calendar("ML", "срок", "2026-12-01", "Сдать проект очереди"))
        test = asyncio.run(layer.feed_calendar("ML", "тест", "2026-12-01", "Отложенный тест по очереди"))
        self.assertEqual(deadline["data"]["status"], "ready")
        self.assertEqual(again["data"]["status"], "same")
        self.assertEqual(again["data"]["key"], deadline["data"]["key"])
        self.assertEqual(test["data"]["kind"], "тест")
        entries = [cmd for cmd in self.calls if "entry" in cmd]
        self.assertEqual(len(entries), 2)
        self.assertTrue(all("--project" not in cmd for cmd in entries))

        self.calls.clear()
        feed._spawn = self.runner([MARKER])
        hidden = asyncio.run(layer.feed_calendar("ML", "срок", "2026-12-02", f"Сдать {MARKER}"))
        self.assertEqual(hidden["data"]["status"], "declined")
        self.assertNotIn(MARKER, json.dumps(hidden, ensure_ascii=False))
        self.assertEqual([cmd for cmd in self.calls if "entry" in cmd], [])


class PullWarnings(unittest.TestCase):
    def test_warnings_come_back_and_a_down_feed_does_not_break_pull(self):
        from lh_nlm import commands as commands_mod

        saved_pull = commands_mod.sync_mod.pull
        saved_spawn = feed._spawn
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        commands_mod.sync_mod.pull = lambda: {"status": "up_to_date"}

        def runner(cmd, timeout):
            payload = envelope(data={"events": []}, warnings=["⚠ код отстал — git pull"])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload, ensure_ascii=False), "")

        feed._spawn = runner
        try:
            ok_pull = asyncio.run(Layer(lambda: None).sync_pull())
            def down(cmd, timeout):
                raise subprocess.TimeoutExpired(cmd, timeout)
            feed._spawn = down
            still = asyncio.run(Layer(lambda: None).sync_pull())
        finally:
            commands_mod.sync_mod.pull = saved_pull
            feed._spawn = saved_spawn
            os.environ.pop(feed.ENV, None)
        self.assertTrue(ok_pull["ok"], ok_pull)
        self.assertEqual(ok_pull["data"]["feed_warnings"], ["⚠ код отстал — git pull"])
        self.assertTrue(still["ok"], still)
        self.assertTrue(still["data"]["feed_warnings"])
        self.assertNotIn(MARKER, json.dumps(still, ensure_ascii=False))


class TakeQueue(unittest.TestCase):
    def setUp(self):
        import tempfile
        from lh.config import init_data

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        init_data(self.root, "laptop")
        self.old_data = os.environ.get("LH_DATA")
        self.old_cmd = os.environ.get(feed.ENV)
        os.environ["LH_DATA"] = str(self.root)
        os.environ[feed.ENV] = json.dumps(["python", "-m", "gornilo"])
        self.spawn = feed._spawn

    def tearDown(self):
        feed._spawn = self.spawn
        if self.old_data is None:
            os.environ.pop("LH_DATA", None)
        else:
            os.environ["LH_DATA"] = self.old_data
        if self.old_cmd is None:
            os.environ.pop(feed.ENV, None)
        else:
            os.environ[feed.ENV] = self.old_cmd
        self.tmp.cleanup()

    def layer(self):
        return Layer(lambda: None)

    def test_unavailable_queues_once(self):
        def runner(cmd, timeout):
            raise subprocess.TimeoutExpired(cmd, timeout)

        feed._spawn = runner
        first = asyncio.run(self.layer().feed_take("2026-10-01T12-30-00_laptop_24bc"))
        second = asyncio.run(self.layer().feed_take("2026-10-01T12-30-00_laptop_24bc"))
        self.assertEqual(first["data"]["status"], "queued")
        self.assertEqual(second["data"]["status"], "queued")
        files = list((self.root / "outbox" / "takes").glob("*.md"))
        self.assertEqual(len(files), 1)
        self.assertNotIn("проект", files[0].read_text(encoding="utf-8"))
        queued = [ev for ev in __import__("lh").journal.read_all(self.root)[0] if ev.type == "take_queued"]
        self.assertEqual(len(queued), 1)

    def test_private_does_not_queue(self):
        payload = envelope(ok=False, kind="private", message=f"проект {MARKER} скрыт")

        def runner(cmd, timeout):
            return subprocess.CompletedProcess(cmd, 1, json.dumps(payload, ensure_ascii=False), "")

        feed._spawn = runner
        result = asyncio.run(self.layer().feed_take("2026-10-01T12-30-00_laptop_24bc"))
        self.assertEqual(result["data"]["status"], "declined")
        self.assertFalse((self.root / "outbox" / "takes").exists())
        text = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(MARKER, text)
        journal_text = "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "journal").rglob("*.jsonl"))
        self.assertNotIn(MARKER, journal_text)

    def test_untake_drops_the_queue_file(self):
        def runner(cmd, timeout):
            raise subprocess.TimeoutExpired(cmd, timeout)

        feed._spawn = runner
        event = "2026-10-01T12-30-00_laptop_24bc"
        asyncio.run(self.layer().feed_take(event))
        dropped = asyncio.run(self.layer().feed_untake(event))
        self.assertEqual(dropped["data"]["status"], "dropped")
        self.assertEqual(list((self.root / "outbox" / "takes").glob("*.md")), [])


class FeedProcess(unittest.TestCase):
    def test_real_subprocess_reads_json(self):
        import sys
        import tempfile

        saved = os.environ.get(feed.ENV)
        script = textwrap.dedent("""\
            import json, sys
            json.dump({"ok": True, "warnings": [], "data": {"n": 1}, "version": "0.5.0",
                       "capabilities": %s}, sys.stdout)
        """ % json.dumps(CAPS))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake_feed.py"
            path.write_text(script, encoding="utf-8")
            os.environ[feed.ENV] = json.dumps([sys.executable, str(path)])
            try:
                reply = feed.call([], 10)
            finally:
                if saved is None:
                    os.environ.pop(feed.ENV, None)
                else:
                    os.environ[feed.ENV] = saved
        self.assertEqual(reply.data["n"], 1)


class KnowledgeRead(unittest.TestCase):
    def test_submit_relays_only_a_receipt_and_sends_a_local_payload(self):
        seen = []

        def runner(cmd, timeout):
            self.assertEqual(cmd[-7:-3], ["knowledge", "submit", "--hub", "learning-hub"])
            path = Path(cmd[cmd.index("--file") + 1])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"id": "sample"})
            seen.append(path)
            reply = {"ok": True, "capabilities": ["knowledge-inbox"],
                     "data": {"id": "a" * 64, "status": "received", "candidate": "omit"}}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(reply), "")

        with patch.dict(os.environ, {feed.ENV: json.dumps(["python", "-m", "gornilo"])}):
            result = feed.knowledge_submit({"id": "sample"}, runner)
        self.assertEqual(set(result), {"id", "status", "duplicate"})
        self.assertFalse(seen[0].exists())

    def test_scoped_read_and_legacy_backend(self):
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            facts = [{"id": "test", "project": "Example", "status": "verified", "value": "topic"},
                     {"id": "other", "project": "Other", "status": "verified", "value": "private"}]
            data = {"hub": "learning-hub", "purpose": "internal", "snapshot": "abc", "facts": facts}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(
                {"ok": True, "capabilities": ["knowledge-registry"], "data": data}), "")

        def legacy(cmd, timeout):
            return subprocess.CompletedProcess(cmd, 2, json.dumps(
                {"ok": False, "capabilities": list(feed.NEEDED), "error": {"kind": "invalid"}}), "")

        with patch.dict(os.environ, {feed.ENV: json.dumps(["python", "-m", "gornilo"])}):
            result = feed.knowledge("test", "Example", runner=run)
            self.assertEqual([fact["id"] for fact in result["facts"]], ["test"])
            self.assertEqual(calls[0][-6:], ["learning-hub", "--purpose", "internal", "--id=test",
                                             "--project=Example", "--json"])
            with self.assertRaises(feed.FeedDown):
                feed.knowledge(runner=legacy)
