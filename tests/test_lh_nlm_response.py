"""Форма единого ответа слоя команд (AS §7.2, D-30)."""
import unittest

from lh_nlm.response import DEFAULTS, KINDS, LayerError, err, is_valid, ok


class ResponseTest(unittest.TestCase):
    def test_ok(self):
        r = ok({"x": 1})
        self.assertEqual(r, {"ok": True, "data": {"x": 1}})
        self.assertTrue(is_valid(r))
        self.assertTrue(is_valid(ok()))

    def test_six_kinds(self):
        self.assertEqual(KINDS, ("vpn", "login", "limit", "unavailable", "library", "sync"))
        for kind in KINDS:
            r = err(kind)
            self.assertTrue(is_valid(r), kind)
            self.assertEqual(r["error"]["kind"], kind)
            self.assertEqual(r["error"]["message_ru"], DEFAULTS[kind][0])
            self.assertIsInstance(r["error"]["retry"], bool)

    def test_vpn_hint_mentions_server(self):
        self.assertIn("смени сервер VPN", err("vpn")["error"]["message_ru"])

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            err("timeout")
        with self.assertRaises(ValueError):
            LayerError("timeout")

    def test_layer_error_to_response(self):
        e = LayerError("sync", "Ветки разошлись", retry=False, detail="git: non-fast-forward")
        r = e.to_response()
        self.assertTrue(is_valid(r))
        self.assertEqual(r["error"], {"kind": "sync", "message_ru": "Ветки разошлись", "retry": False})
        self.assertNotIn("non-fast-forward", r["error"]["message_ru"])

    def test_invalid_shapes(self):
        self.assertFalse(is_valid({"ok": True, "error": {}}))
        self.assertFalse(is_valid({"ok": False, "error": {"kind": "vpn"}}))
        self.assertFalse(is_valid({"ok": False, "data": 1, "error": err("vpn")["error"]}))
        self.assertFalse(is_valid({"ok": "yes"}))


if __name__ == "__main__":
    unittest.main()
