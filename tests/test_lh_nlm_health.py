"""health и виды ошибок: разбор исключений, один повтор, бюджет времени (AS §7.3, §10, D-30)."""
import asyncio
import unittest

from lh_nlm.commands import Layer
from lh_nlm.health import classify
from lh_nlm.response import LayerError, is_valid
from lh_nlm_fakes import FakeExecutor


def named(name, base=Exception, text=""):
    """Исключение с именем класса библиотеки — без импорта самой библиотеки."""
    return type(name, (base,), {})(text)


class ClassifyTest(unittest.TestCase):
    def test_gate_is_vpn(self):
        e = ValueError("NotebookLM redirected this request to its region / anti-abuse access gate: "
                       "https://notebook.google/ (location=unsupported)")
        self.assertEqual(classify(e).kind, "vpn")

    def test_login(self):
        self.assertEqual(classify(named("AuthError", text="x")).kind, "login")
        self.assertEqual(classify(RuntimeError("Authentication expired")).kind, "login")

    def test_limit(self):
        self.assertEqual(classify(named("RateLimitError")).kind, "limit")

    def test_network(self):
        self.assertEqual(classify(asyncio.TimeoutError()).kind, "unavailable")
        self.assertEqual(classify(ConnectionResetError()).kind, "unavailable")
        self.assertEqual(classify(named("ConnectTimeout")).kind, "unavailable")
        self.assertEqual(classify(named("RPCTimeoutError")).kind, "unavailable")

    def test_other_is_library_without_leaking_detail(self):
        e = classify(KeyError("секрет"))
        self.assertEqual(e.kind, "library")
        self.assertIn("KeyError", e.message_ru)
        self.assertNotIn("секрет", e.message_ru)
        self.assertIn("секрет", e.detail)

    def test_layer_error_passes(self):
        e = LayerError("sync")
        self.assertIs(classify(e), e)


def run(coro):
    return asyncio.run(coro)


class HealthCommandTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeExecutor()
        self.layer = Layer(lambda: self.fake)

    def test_health_ok(self):
        r = run(self.layer.health())
        self.assertTrue(is_valid(r))
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["vpn"], "ok")
        self.assertEqual(r["data"]["language"], "ru")
        self.assertTrue(self.fake.opened)

    def test_health_gate(self):
        self.fake.fail["open"] = ValueError("access gate (location=unsupported)")
        r = run(self.layer.health())
        self.assertEqual(r["error"]["kind"], "vpn")
        self.assertTrue(r["error"]["retry"])

    def test_health_login(self):
        self.fake.fail["open"] = named("AuthError", text="Authentication expired")
        r = run(self.layer.health())
        self.assertEqual(r["error"]["kind"], "login")
        self.assertFalse(r["error"]["retry"])

    def test_health_limit_exhausted(self):
        self.fake.remaining_percent = 0
        r = run(self.layer.health())
        self.assertEqual(r["error"]["kind"], "limit")
        self.assertIn("2026-11-17T20:00:00", r["error"]["message_ru"])

    def test_unavailable_retried_once(self):
        fakes = [FakeExecutor(), FakeExecutor()]
        fakes[0].fail["account"] = named("ConnectTimeout")
        layer = Layer(lambda: fakes.pop(0))
        r = run(layer.health())
        self.assertTrue(r["ok"], r)

    def test_unavailable_twice_gives_error(self):
        self.fake.fail["account"] = [named("ConnectTimeout"), named("ReadTimeout")]
        r = run(self.layer.health())
        self.assertEqual(r["error"]["kind"], "unavailable")
        self.assertTrue(r["error"]["retry"])

    def test_budget(self):
        async def slow(_ex):
            await asyncio.sleep(1)

        layer = Layer(lambda: self.fake, budget_s=0.2)
        r = run(layer.run("slow", slow, retry_unavailable=False))
        self.assertEqual(r["error"]["kind"], "unavailable")
        self.assertIn("не уложилась", r["error"]["message_ru"])

    def test_library_error(self):
        async def broken(_ex):
            raise KeyError("x")

        r = run(self.layer.run("broken", broken))
        self.assertEqual(r["error"]["kind"], "library")
        self.assertFalse(r["error"]["retry"])


if __name__ == "__main__":
    unittest.main()
