"""Окружение слоя (setup/layer_venv.py): разбор версий, сверка, итог тестов, создание и откат — без настоящего pip."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import layer_venv  # noqa: E402
import setup_common  # noqa: E402
from setup_common import SetupError  # noqa: E402


def done(stdout: str = "", stderr: str = "", code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, stderr)


class FakeVenvRunner:
    """Подмена запуска команд: «создаёт» окружение и отвечает как годный venv."""

    def __init__(self, version: str = "3.12", freeze: str | None = None, tests: str = "Ran 3 tests\n\nOK"):
        self.calls: list = []
        self.version = version
        self.freeze = layer_venv.CONSTRAINTS.read_text(encoding="utf-8") if freeze is None else freeze
        self.tests = tests

    def __call__(self, cmd, cwd=None, timeout=None, env=None):
        cmd = [str(c) for c in cmd]
        self.calls.append(cmd)
        if cmd[1:3] == ["-m", "venv"]:
            py, pyw = layer_venv.venv_exes(Path(cmd[3]))
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("", encoding="utf-8")
            pyw.write_text("", encoding="utf-8")
            (Path(cmd[3]) / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
            return done()
        if "sys.version_info" in " ".join(cmd):
            return done(self.version + "\n")
        if cmd[1:4] == ["-m", "pip", "freeze"]:
            return done(self.freeze)
        if cmd[1:4] == ["-m", "pip", "check"]:
            return done("No broken requirements found.\n")
        if cmd[1:4] == ["-m", "pip", "install"]:
            return done("Successfully installed\n")
        if "import notebooklm, mcp" in " ".join(cmd):
            return done("ok\n")
        if cmd[1:4] == ["-m", "unittest", "discover"]:
            return done("", self.tests)
        raise AssertionError(f"неожиданная команда: {cmd}")


class PinsTests(unittest.TestCase):
    def test_normalize_and_parse(self):
        pins = layer_venv.parse_pins("# заметка\n-r other.txt\nPydantic_Core==2.50.4\nnotebooklm-py[cookies]==0.8.6  # слой\n"
                                     "typing.extensions==4.16.0\nbroken-line\n")
        self.assertEqual(pins, {"pydantic-core": "2.50.4", "notebooklm-py": "0.8.6", "typing-extensions": "4.16.0"})

    def test_constraints_file_is_exact_and_matches_requirements(self):
        text = layer_venv.CONSTRAINTS.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.strip() and not line.startswith("#"):
                self.assertRegex(line, r"^[A-Za-z0-9_.\-]+==[^=\s]+$", line)
        pins = layer_venv.parse_pins(text)
        for name in layer_venv.EXCLUDED:
            self.assertNotIn(name, pins)
        req = layer_venv.parse_pins((REPO / "lh_nlm" / "requirements.txt").read_text(encoding="utf-8"))
        self.assertEqual(req, {"notebooklm-py": "0.8.6", "mcp": "2.3.0"})
        for name, version in req.items():
            self.assertEqual(pins.get(name), version, f"{name} в constraints не совпадает с requirements.txt")

    def test_compare(self):
        diff = layer_venv.compare({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "9", "d": "4"})
        self.assertEqual(diff, {"missing": ["c"], "extra": ["d"], "different": [("b", "2", "9")]})

    def test_freeze_lines_sorted_without_tools(self):
        lines = layer_venv.freeze_lines("pip==25.0.1\nrich==15.0.0\nAnyio==4.16.0\nsetuptools==80\n")
        self.assertEqual(lines, ["Anyio==4.16.0", "rich==15.0.0"])


class UnittestSummaryTests(unittest.TestCase):
    def test_ok(self):
        r = layer_venv.parse_unittest("....\n------\nRan 95 tests in 43.100s\n\nOK\n")
        self.assertEqual((r["ran"], r["ok"], r["skipped"]), (95, True, 0))

    def test_skipped_counts(self):
        r = layer_venv.parse_unittest("Ran 95 tests in 9s\n\nOK (skipped=14)\n")
        self.assertEqual((r["ok"], r["skipped"]), (True, 14))

    def test_failed(self):
        r = layer_venv.parse_unittest("Ran 3 tests in 1s\n\nFAILED (failures=1, skipped=1)\n")
        self.assertEqual((r["ok"], r["skipped"]), (False, 1))

    def test_no_summary(self):
        self.assertFalse(layer_venv.parse_unittest("Traceback …")["ok"])


class CodeRootTests(unittest.TestCase):
    def test_worktree_points_to_main_checkout(self):
        runner = lambda cmd, cwd=None, **k: done("C:/Coding/Learning-hub/.git\n")  # noqa: E731
        self.assertEqual(setup_common.code_root(Path("C:/Coding/Learning-hub/.claude/worktrees/b-4"), runner),
                         Path("C:/Coding/Learning-hub"))

    def test_without_git_stays(self):
        def no_git(cmd, cwd=None, **k):
            raise FileNotFoundError("git")
        self.assertEqual(setup_common.code_root(Path("X:/code"), no_git), Path("X:/code"))
        self.assertEqual(setup_common.code_root(Path("X:/code"), lambda *a, **k: done("", "fatal", 128)), Path("X:/code"))


class CreateRemoveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_wrong_python_refused(self):
        with self.assertRaises(SetupError):
            layer_venv.create(self.root, FakeVenvRunner(), python_exe="py", version=(3, 13))

    def test_install_commands_use_requirements_and_constraints(self):
        cmds = layer_venv.install_commands("C:/Python312/python.exe", self.root)
        self.assertEqual(cmds[0], ["C:/Python312/python.exe", "-m", "venv", str(self.root / ".venv")])
        self.assertIn("-r", cmds[1])
        self.assertEqual(cmds[1][cmds[1].index("-c") + 1], str(layer_venv.CONSTRAINTS))
        self.assertTrue(cmds[1][cmds[1].index("-r") + 1].endswith("requirements.txt"))

    def test_create_new_then_again_without_changes(self):
        runner = FakeVenvRunner()
        out = layer_venv.create(self.root, runner, python_exe="py312", version=(3, 12))
        self.assertTrue(out[-1].startswith("готово"))
        self.assertEqual(runner.calls[0][:3], ["py312", "-m", "venv"])
        self.assertTrue(any(c[1:4] == ["-m", "pip", "install"] for c in runner.calls))
        again = FakeVenvRunner()
        out = layer_venv.create(self.root, again, python_exe="py312", version=(3, 12))
        self.assertTrue(out[-1].startswith("без изменений"))
        self.assertFalse(any(c[1:3] == ["-m", "venv"] or c[1:4] == ["-m", "pip", "install"] for c in again.calls))

    def test_existing_venv_with_missing_package_is_topped_up(self):
        layer_venv.create(self.root, FakeVenvRunner(), python_exe="py312", version=(3, 12))
        partial = "\n".join(l for l in layer_venv.CONSTRAINTS.read_text(encoding="utf-8").splitlines()
                            if not l.startswith("rich=="))
        runner = FakeVenvRunner(freeze=partial)
        with self.assertRaises(SetupError):  # после доустановки подмена всё ещё без rich — проверка не проходит
            layer_venv.create(self.root, runner, python_exe="py312", version=(3, 12))
        self.assertFalse(any(c[1:3] == ["-m", "venv"] for c in runner.calls))
        self.assertTrue(any(c[1:4] == ["-m", "pip", "install"] for c in runner.calls))

    def test_check_reports_skipped_tests(self):
        layer_venv.create(self.root, FakeVenvRunner(), python_exe="py312", version=(3, 12))
        problems, _ = layer_venv.check_venv(self.root, FakeVenvRunner(tests="Ran 5 tests\n\nOK (skipped=2)"), tests_dir=self.root)
        self.assertTrue(any("пропуски" in p for p in problems), problems)
        problems, info = layer_venv.check_venv(self.root, FakeVenvRunner(), tests_dir=self.root)
        self.assertEqual(problems, [])
        self.assertTrue(any("автотесты" in i for i in info))

    def test_check_reports_version_and_wrong_python(self):
        layer_venv.create(self.root, FakeVenvRunner(), python_exe="py312", version=(3, 12))
        problems, _ = layer_venv.check_venv(self.root, FakeVenvRunner(version="3.13", freeze="rich==1.0\nextra-pkg==1\n"))
        joined = "\n".join(problems)
        self.assertIn("нужен 3.12", joined)
        self.assertIn("rich: стоит 1.0", joined)
        self.assertIn("лишний пакет extra-pkg", joined)

    def test_remove_guards(self):
        self.assertTrue(layer_venv.remove(self.root, yes=True).startswith("без изменений"))
        (self.root / ".venv").mkdir()
        with self.assertRaises(SetupError):  # нет pyvenv.cfg — не наше окружение
            layer_venv.remove(self.root, yes=True)
        (self.root / ".venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
        with self.assertRaises(SetupError):  # без --yes
            layer_venv.remove(self.root, yes=False)
        self.assertTrue(layer_venv.remove(self.root, yes=True).startswith("удалено"))
        self.assertFalse((self.root / ".venv").exists())


class InAppTests(unittest.TestCase):
    def test_refuse_inside_app_package(self):
        with self.assertRaises(SetupError):
            setup_common.refuse_in_app(lambda: True)
        setup_common.refuse_in_app(lambda: False)

    def test_package_check_answers_bool(self):
        self.assertIsInstance(setup_common.in_app_package(), bool)


if __name__ == "__main__":
    unittest.main()
