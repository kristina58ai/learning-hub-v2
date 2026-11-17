"""Исполнитель-библиотека без сети: перевод исключений и разбор ответов библиотеки (подменённый клиент)."""
import asyncio
import importlib.util
import json
import unittest
from types import SimpleNamespace
from unittest import mock

HAS_LIB = importlib.util.find_spec("notebooklm") is not None


def run(coro):
    return asyncio.run(coro)


@unittest.skipUnless(HAS_LIB, "notebooklm-py не установлен")
class TranslateTest(unittest.TestCase):
    def test_kinds(self):
        from notebooklm.exceptions import AuthError, NetworkError, RateLimitError, RPCTimeoutError

        from lh_nlm.executors.library import translate

        gate = ValueError("NotebookLM redirected this request to its region / anti-abuse access gate: "
                          "https://notebook.google/ (location=unsupported)")
        self.assertEqual(translate(gate).kind, "vpn")
        self.assertEqual(translate(AuthError("Authentication expired")).kind, "login")
        self.assertEqual(translate(RateLimitError("429")).kind, "limit")
        self.assertEqual(translate(NetworkError("down")).kind, "unavailable")
        self.assertEqual(translate(RPCTimeoutError("slow")).kind, "unavailable")
        self.assertEqual(translate(KeyError("x")).kind, "library")

    def test_transient_live_errors_are_unavailable(self):
        from notebooklm.exceptions import ArtifactDownloadError, ClientError

        from lh_nlm.executors.library import translate

        denied = translate(ClientError("The server rejected this request (permission denied). If you have multiple"))
        self.assertEqual((denied.kind, denied.retry), ("unavailable", True))
        self.assertIn("permission denied", denied.message_ru)
        self.assertEqual(translate(ClientError("bad request")).kind, "library")
        dl = translate(ArtifactDownloadError("quiz", details="Failed to fetch content"))
        self.assertEqual(dl.kind, "unavailable")


class AsyncMockNS(SimpleNamespace):
    """Пространство имён с асинхронными методами-подменами."""


def amock(return_value=None, side_effect=None):
    return mock.AsyncMock(return_value=return_value, side_effect=side_effect)


@unittest.skipUnless(HAS_LIB, "notebooklm-py не установлен")
class LibraryExecutorTest(unittest.TestCase):
    def make(self, **apis):
        from lh_nlm.executors.library import LibraryExecutor

        ex = LibraryExecutor()
        ex.client = SimpleNamespace(**apis)
        return ex

    def test_open_disables_library_retry(self):
        from lh_nlm.executors.library import LibraryExecutor

        class Ctx:
            async def __aenter__(self):
                return "client"

            async def __aexit__(self, *a):
                return False

        with mock.patch("notebooklm.NotebookLMClient.from_storage", return_value=Ctx()) as fs:
            ex = LibraryExecutor(profile="default")
            run(ex.open())
        cfg = fs.call_args.kwargs["config"]
        self.assertEqual((cfg.retry.rate_limit_max_retries, cfg.retry.server_error_max_retries), (0, 0))
        self.assertEqual(ex.client, "client")

    def test_open_gate_is_vpn(self):
        from lh_nlm.executors.library import LibraryExecutor
        from lh_nlm.response import LayerError

        class Ctx:
            async def __aenter__(self):
                raise ValueError("access gate (location=unsupported)")

            async def __aexit__(self, *a):
                return False

        with mock.patch("notebooklm.NotebookLMClient.from_storage", return_value=Ctx()):
            with self.assertRaises(LayerError) as cm:
                run(LibraryExecutor().open())
        self.assertEqual(cm.exception.kind, "vpn")

    def test_generate_returns_pending_and_limit_on_quota(self):
        from lh_nlm.response import LayerError

        ok_status = SimpleNamespace(task_id="t1", status="pending", error=None, error_code=None)
        ex = self.make(artifacts=AsyncMockNS(generate_quiz=amock(ok_status)))
        a = run(ex.generate("nb", "quiz", "темы"))
        self.assertEqual((a.id, a.status, a.kind), ("t1", "pending", "quiz"))
        bad = SimpleNamespace(task_id="t2", status="failed", error="quota", error_code="USER_DISPLAYABLE_ERROR")
        ex = self.make(artifacts=AsyncMockNS(generate_flashcards=amock(bad)))
        with self.assertRaises(LayerError) as cm:
            run(ex.generate("nb", "flashcards", "темы"))
        self.assertEqual(cm.exception.kind, "limit")

    def test_list_artifacts_uses_status_str(self):
        art = SimpleNamespace(id="a1", title="ML 2026-11-17", status_str="completed")
        api = AsyncMockNS(list=amock([art]))
        ex = self.make(artifacts=api)
        got = run(ex.list_artifacts("nb", "flashcards"))
        self.assertEqual((got[0].title, got[0].status, got[0].kind), ("ML 2026-11-17", "completed", "flashcards"))
        from notebooklm import ArtifactType

        self.assertEqual(api.list.call_args.kwargs["artifact_type"], ArtifactType.FLASHCARDS)

    def test_download_reads_json_and_cleans_temp(self):
        written = {}

        async def fake_download(nb, path, artifact_id=None, output_format="json"):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"questions": [{"question": "ёжик?"}]}, f, ensure_ascii=False)
            written["path"] = path
            return path

        ex = self.make(artifacts=AsyncMockNS(download_quiz=fake_download))
        data = run(ex.download_artifact("nb", "a1", "quiz"))
        self.assertEqual(data["questions"][0]["question"], "ёжик?")
        import os

        self.assertFalse(os.path.exists(written["path"]))

    def test_network_error_in_call_is_unavailable(self):
        from notebooklm.exceptions import NetworkError

        from lh_nlm.response import LayerError

        ex = self.make(notebooks=AsyncMockNS(list=amock(side_effect=NetworkError("reset"))))
        with self.assertRaises(LayerError) as cm:
            run(ex.list_notebooks())
        self.assertEqual(cm.exception.kind, "unavailable")

    def test_mind_map_named_and_tree_returned(self):
        res = SimpleNamespace(mind_map={"name": "Тема", "children": []}, note_id="n1")
        maps = AsyncMockNS(rename=amock(None))
        ex = self.make(artifacts=AsyncMockNS(generate_mind_map=amock(res)), mind_maps=maps)
        m = run(ex.generate_mind_map("nb", "схема", "Тема · карта"))
        self.assertEqual((m.id, m.title, m.tree["name"]), ("n1", "Тема · карта", "Тема"))
        self.assertEqual(maps.rename.call_args.args[:3], ("nb", "n1", "Тема · карта"))


if __name__ == "__main__":
    unittest.main()
