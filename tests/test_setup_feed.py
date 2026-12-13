"""Команда ленты пишется в реестр пользователя и в запись сервера, а не в файлы репозитория."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import claude_mcp  # noqa: E402
import feed_env  # noqa: E402
from setup_common import SetupError  # noqa: E402
from test_setup_env import FakeRegistry, Notify  # noqa: E402


class FeedEnv(unittest.TestCase):
    def test_value_stays_out_of_the_repo(self):
        value = json.dumps([sys.executable, "-m", "gornilo"], ensure_ascii=False)
        before = {path: path.read_bytes() for path in (REPO / "setup").glob("*.py")}
        registry = FakeRegistry()
        with tempfile.TemporaryDirectory() as raw:
            lines = feed_env.set_value(registry, value, force=False, notify=Notify(), local=Path(raw))
        self.assertEqual(registry.get(feed_env.NAME)[0], value)
        self.assertTrue(any(feed_env.NAME in line for line in lines))
        self.assertEqual(before, {path: path.read_bytes() for path in (REPO / "setup").glob("*.py")})
        self.assertNotIn(sys.executable, (REPO / "setup" / "feed_env.py").read_text(encoding="utf-8"))

    def test_plain_command_becomes_a_json_list(self):
        registry = FakeRegistry()
        with tempfile.TemporaryDirectory() as raw:
            feed_env.set_value(registry, 'python -m gornilo', force=False, notify=Notify(), local=Path(raw))
        self.assertEqual(json.loads(registry.get(feed_env.NAME)[0]), ["python", "-m", "gornilo"])

    def test_other_value_needs_force(self):
        registry = FakeRegistry({feed_env.NAME: ("[\"other\"]", 2)})
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaises(SetupError):
                feed_env.set_value(registry, "python -m gornilo", force=False, notify=Notify(), local=Path(raw))

    def test_server_entry_copies_the_command(self):
        without = claude_mcp.server_entry(REPO, REPO / "data", REPO / "local")
        self.assertNotIn("LH_FEED_CMD", without["env"])
        with_feed = claude_mcp.server_entry(REPO, REPO / "data", REPO / "local", '["python","-m","gornilo"]')
        self.assertEqual(with_feed["env"]["LH_FEED_CMD"], '["python","-m","gornilo"]')

    def test_instruction_block_mentions_the_feed(self):
        text = (REPO / "project_instructions.md").read_text(encoding="utf-8")
        self.assertIn("Версия блока: 3", text)
        self.assertIn("feed_summary", text)
        self.assertIn("feed_warnings", text)
        self.assertNotIn("gornilo", text.lower())
