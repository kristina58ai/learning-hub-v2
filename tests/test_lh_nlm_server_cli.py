"""Сервер MCP и командная строка: инструменты слоя и ленты, единый ответ, stdio-проба без Google."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from lh_nlm import cli
from lh_nlm.commands import Layer
from lh_nlm.response import is_valid
from lh_nlm_fakes import FakeExecutor

HAS_MCP = importlib.util.find_spec("mcp") is not None
REPO = Path(__file__).resolve().parents[1]
TOOLS = {"health", "notebook_ensure", "source_add", "conspect_save", "materials", "deck", "outbox_flush",
         "export", "sync_pull", "sync_push", "auth_refresh",
         "feed_summary", "feed_knowledge", "knowledge_submit", "feed_take", "feed_untake", "feed_calendar"}


def run(coro):
    return asyncio.run(coro)


def tool_payload(result):
    """Ответ слоя из результата call_tool: структурированный или текст JSON."""
    sc = getattr(result, "structured_content", None)
    if isinstance(sc, dict):
        return sc.get("result", sc)
    for c in getattr(result, "content", []) or []:
        text = getattr(c, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError(f"нет ответа: {result!r}")


@unittest.skipUnless(HAS_MCP, "mcp не установлен")
class ServerTest(unittest.TestCase):
    def setUp(self):
        from lh_nlm.server import build

        self.fake = FakeExecutor(courses=("ML",))
        self.server = build(Layer(lambda: self.fake))

    def test_tool_names(self):
        names = {t.name for t in run(self.server.list_tools())}
        self.assertEqual(names, TOOLS)

    def test_call_returns_layer_response(self):
        r = tool_payload(run(self.server.call_tool("notebook_ensure", {"course": "ML"})))
        self.assertTrue(is_valid(r) and r["ok"], r)
        self.assertEqual(r["data"]["title"], "LH · ML")

    def test_deck_with_due_list(self):
        r = tool_payload(run(self.server.call_tool(
            "deck", {"day": "2026-11-17", "due": [{"course": "ML", "topics": ["Градиентный спуск"]}]})))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["decks"][0]["deck"], "ML 2026-11-17")

    def test_error_is_response_not_exception(self):
        self.fake.fail["open"] = ValueError("access gate (location=unsupported)")
        r = tool_payload(run(self.server.call_tool("health", {})))
        self.assertEqual(r["error"]["kind"], "vpn")


class CliTest(unittest.TestCase):
    def call(self, *argv, fake=None):
        fake = fake or FakeExecutor(courses=("ML",))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv), layer_factory=lambda: Layer(lambda: fake))
        return code, json.loads(out.getvalue()), fake

    def test_health(self):
        code, r, fake = self.call("health")
        self.assertEqual(code, 0)
        self.assertTrue(r["ok"])
        self.assertTrue(fake.closed)

    def test_hyphen_alias_and_error_code(self):
        fake = FakeExecutor()
        fake.fail["open"] = RuntimeError("Authentication expired")
        code, r, _ = self.call("auth-refresh", fake=fake)
        self.assertEqual(code, 1)
        self.assertEqual(r["error"]["kind"], "login")

    def test_conspect_from_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write("ёжик, щука")
        try:
            code, r, fake = self.call("conspect_save", "ML", "Тема", "--text-file", f.name, "--day", "2026-11-17")
        finally:
            os.unlink(f.name)
        self.assertEqual(code, 0, r)
        nb = next(iter(fake.notes))
        self.assertEqual(fake.notes[nb][0].content, "ёжик, щука")

    def test_deck_due_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump([{"course": "ML", "topics": ["Тема"]}], f, ensure_ascii=False)
        try:
            code, r, _ = self.call("deck", "2026-11-17", "--due-file", f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(code, 0, r)
        self.assertEqual(r["data"]["status"], "ordered")


@unittest.skipUnless(HAS_MCP, "mcp не установлен")
class StdioProbeTest(unittest.TestCase):
    """Сервер поднимается по stdio и отдаёт список инструментов — без обращения к Google."""

    def test_initialize_and_list_tools(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = dict(os.environ, PYTHONIOENCODING="utf-8")

        async def probe():
            params = StdioServerParameters(command=sys.executable, args=["-m", "lh_nlm.server"], cwd=str(REPO),
                                           env=env)
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    t0 = time.monotonic()
                    init = await s.initialize()
                    tools = (await s.list_tools()).tools
                    return init.server_info.name, {t.name for t in tools}, time.monotonic() - t0

        name, tools, took = asyncio.run(probe())
        self.assertEqual(name, "lh-nlm")
        self.assertEqual(tools, TOOLS)
        self.assertLess(took, 30)


if __name__ == "__main__":
    unittest.main()
