"""Регистрация сервера в Claude Desktop (setup/claude_mcp.py): слияние, откат, поиск файла, ожидание — на копиях."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import claude_mcp  # noqa: E402
from setup_common import SetupError  # noqa: E402

ORIGINAL = {"coworkUserFilesPath": "C:\\Users\\Тихон\\Documents\\Claude",
            "preferences": {"theme": "dark", "заметка": "кириллица"}}


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = self.dir / "claude_desktop_config.json"
        self.cfg.write_text(claude_mcp.dumps(ORIGINAL), encoding="utf-8", newline="\n")
        self.local = self.dir / ".learning-hub"
        self.entry = claude_mcp.server_entry(Path("C:/Coding/Learning-hub"), Path("C:/Coding/Learning-hub-data"),
                                             Path("C:/Users/Тихон/.learning-hub"))

    def tearDown(self):
        self.tmp.cleanup()

    def _add(self):
        return claude_mcp.change(self.cfg, lambda c: claude_mcp.merge_add(c, self.entry), False, self.local, 0)

    def test_entry_shape(self):
        self.assertTrue(self.entry["command"].endswith("python.exe"))
        self.assertEqual(self.entry["args"], ["-m", "lh_nlm.server"])
        self.assertEqual(set(self.entry["env"]), {"PYTHONPATH", "LH_DATA", "LH_LOCAL"})
        self.assertNotIn("-I", self.entry["args"])
        self.assertNotIn("cwd", self.entry)

    def test_add_keeps_everything_else_and_repeat_is_noop(self):
        out = self._add()
        self.assertTrue(out[-1].startswith("записано"))
        cfg = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(cfg["coworkUserFilesPath"], ORIGINAL["coworkUserFilesPath"])
        self.assertEqual(cfg["preferences"], ORIGINAL["preferences"])
        self.assertEqual(cfg["mcpServers"]["lh-nlm"], self.entry)
        self.assertEqual(len(list((self.local / "setup" / "backups").iterdir())), 1)
        before = self.cfg.stat().st_mtime_ns
        self.assertTrue(self._add()[0].startswith("без изменений"))
        self.assertEqual(self.cfg.stat().st_mtime_ns, before)

    def test_add_then_remove_restores_bytes(self):
        original = self.cfg.read_bytes()
        self._add()
        claude_mcp.change(self.cfg, claude_mcp.merge_remove, False, self.local, 0)
        self.assertEqual(self.cfg.read_bytes(), original)
        self.assertTrue(claude_mcp.change(self.cfg, claude_mcp.merge_remove, False, self.local, 0)[0].startswith("без изменений"))

    def test_foreign_servers_survive(self):
        cfg = dict(ORIGINAL, mcpServers={"other": {"command": "x"}})
        self.cfg.write_text(claude_mcp.dumps(cfg), encoding="utf-8")
        self._add()
        claude_mcp.change(self.cfg, claude_mcp.merge_remove, False, self.local, 0)
        self.assertEqual(json.loads(self.cfg.read_text(encoding="utf-8"))["mcpServers"], {"other": {"command": "x"}})

    def test_bom_is_read_and_broken_json_untouched(self):
        self.cfg.write_bytes(b"\xef\xbb\xbf" + claude_mcp.dumps(ORIGINAL).encode("utf-8"))
        self._add()
        self.assertIn("lh-nlm", json.loads(self.cfg.read_text(encoding="utf-8"))["mcpServers"])
        self.cfg.write_text("{ broken", encoding="utf-8")
        with self.assertRaises(SetupError):
            self._add()
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), "{ broken")

    def test_diff(self):
        self._add()
        lines = claude_mcp.diff(ORIGINAL, claude_mcp.read_config(self.cfg))
        self.assertEqual(lines, ["+ mcpServers"])
        self.assertEqual(claude_mcp.diff({"a": {"b": 1}}, {"a": {"b": 2}}), ["~ a.b"])


class FindTests(unittest.TestCase):
    def test_store_plain_none_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            la, ra = Path(tmp) / "Local", Path(tmp) / "Roaming"
            with self.assertRaises(SetupError):
                claude_mcp.find_config(la, ra)
            store = la / "Claude-Data" / "claude_pzs8sxrjxfjjc" / "claude_desktop_config.json"
            store.parent.mkdir(parents=True)
            store.write_text("{}", encoding="utf-8")
            self.assertEqual(claude_mcp.find_config(la, ra), store)
            plain = ra / "Claude" / "claude_desktop_config.json"
            plain.parent.mkdir(parents=True)
            plain.write_text("{}", encoding="utf-8")
            with self.assertRaises(SetupError):
                claude_mcp.find_config(la, ra)
            store.unlink()
            self.assertEqual(claude_mcp.find_config(la, ra), plain)


class ProcessTests(unittest.TestCase):
    def test_only_desktop_app_counts(self):
        store = "C:\\Program Files\\WindowsApps\\Claude_1.0.0.0_x64__pzs8sxrjxfjjc\\app\\claude.exe"
        plain = "C:\\Users\\u\\AppData\\Local\\AnthropicClaude\\app-1.0\\claude.exe"
        cli = "C:\\Users\\Тихон\\.local\\bin\\claude.exe"
        self.assertTrue(claude_mcp.is_app_process(store))
        self.assertTrue(claude_mcp.is_app_process(plain))
        self.assertFalse(claude_mcp.is_app_process(cli))
        self.assertFalse(claude_mcp.is_app_process(""))
        procs = claude_mcp.app_processes(lambda: [(1, store), (2, cli), (3, "")])
        self.assertEqual(procs, [(1, store)])

    def test_wait_until_closed_or_timeout(self):
        clock = {"t": 0.0}
        seq = [[(1, "x")], [(1, "x")], []]
        claude_mcp.wait_closed(lambda: seq.pop(0), 60, sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
                               clock=lambda: clock["t"], notify=lambda m: None)
        self.assertEqual(seq, [])
        clock["t"] = 0.0
        with self.assertRaises(SetupError):
            claude_mcp.wait_closed(lambda: [(1, "x")], 5, sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
                                   clock=lambda: clock["t"], notify=lambda m: None)

    def test_real_file_waits_and_rechecks(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "claude_desktop_config.json"
            cfg.write_text(claude_mcp.dumps(ORIGINAL), encoding="utf-8")
            entry = claude_mcp.server_entry(Path("C:/c"), Path("C:/d"), Path("C:/l"))
            calls = {"n": 0}

            def reopened():  # закрыто при ожидании, снова открыто перед записью
                calls["n"] += 1
                return [] if calls["n"] == 1 else [(9, "x")]

            with self.assertRaises(SetupError):
                claude_mcp.change(cfg, lambda c: claude_mcp.merge_add(c, entry), True, Path(tmp) / "l", 5, list_fn=reopened)
            self.assertNotIn("mcpServers", json.loads(cfg.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
