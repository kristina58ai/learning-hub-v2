"""Папка слоя (setup/user_env.py): запись LH_LOCAL в реестр пользователя и откат — на подменённом реестре."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import user_env  # noqa: E402
from setup_common import SetupError  # noqa: E402


class FakeRegistry(user_env.Registry):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value, kind):
        self.values[name] = (value, kind)

    def delete(self, name):
        del self.values[name]


class Notify:
    def __init__(self):
        self.count = 0

    def __call__(self):
        self.count += 1
        return True


class UserEnvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.local = Path(self.tmp.name) / ".learning-hub"

    def tearDown(self):
        self.tmp.cleanup()

    def test_value_is_expandable_profile_path(self):
        self.assertEqual(user_env.VALUE, "%USERPROFILE%\\.learning-hub")
        self.assertEqual(user_env.REG_EXPAND_SZ, 2)

    def test_set_then_repeat_without_broadcast(self):
        reg, notify = FakeRegistry(), Notify()
        user_env.set_value(reg, False, notify, self.local)
        self.assertEqual(reg.values["LH_LOCAL"], (user_env.VALUE, user_env.REG_EXPAND_SZ))
        self.assertTrue((self.local / "logs").is_dir())
        self.assertEqual(notify.count, 1)
        out = user_env.set_value(reg, False, notify, self.local)
        self.assertTrue(out[0].startswith("без изменений"))
        self.assertEqual(notify.count, 1)

    def test_other_value_needs_force_and_is_restored_on_unset(self):
        reg, notify = FakeRegistry({"LH_LOCAL": ("D:\\elsewhere", 1)}), Notify()
        with self.assertRaises(SetupError):
            user_env.set_value(reg, False, notify, self.local)
        self.assertEqual(reg.values["LH_LOCAL"], ("D:\\elsewhere", 1))
        user_env.set_value(reg, True, notify, self.local)
        self.assertEqual(reg.values["LH_LOCAL"][0], user_env.VALUE)
        out = user_env.unset_value(reg, False, notify, self.local)
        self.assertIn("возвращено прежнее", out[0])
        self.assertEqual(reg.values["LH_LOCAL"], ("D:\\elsewhere", 1))
        self.assertFalse((self.local / "setup" / "env-previous.json").exists())

    def test_unset_removes_only_our_value(self):
        reg, notify = FakeRegistry(), Notify()
        self.assertTrue(user_env.unset_value(reg, False, notify, self.local)[0].startswith("без изменений"))
        user_env.set_value(reg, False, notify, self.local)
        user_env.unset_value(reg, False, notify, self.local)
        self.assertNotIn("LH_LOCAL", reg.values)
        self.assertTrue(self.local.is_dir(), "папка слоя при откате не удаляется")
        reg = FakeRegistry({"LH_LOCAL": ("D:\\foreign", 2)})
        with self.assertRaises(SetupError):
            user_env.unset_value(reg, False, notify, self.local)

    def test_data_folder_is_not_global(self):
        source = (REPO / "setup" / "user_env.py").read_text(encoding="utf-8")
        self.assertNotIn('NAME = "LH_DATA"', source)
        self.assertEqual(user_env.NAME, "LH_LOCAL")


if __name__ == "__main__":
    unittest.main()
