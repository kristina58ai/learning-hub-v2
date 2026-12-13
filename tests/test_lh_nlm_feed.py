"""Переходник ленты: нет команды, чтение ответа, отказ private не попадает в журнал."""
import asyncio
import json
import os
import subprocess
import textwrap
import unittest
from pathlib import Path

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
