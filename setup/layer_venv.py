"""Окружение слоя команд lh-nlm (AS §5: отдельный venv слоя, версии закреплены): `<основная папка кода>\\.venv`.

    py -3.12 setup\\layer_venv.py create                 создать или доустановить окружение
    py -3.12 setup\\layer_venv.py check [--tests ПАПКА]  проверить: Python 3.12, точные версии, импорт, pip check;
                                                       с --tests — автотесты этой папки, пропуски = провал (T-16)
    py -3.12 setup\\layer_venv.py remove --yes           откат: удалить окружение
    py -3.12 setup\\layer_venv.py freeze --from VENV [--write]   снять точные версии с проверенного окружения

`--code-root ПАПКА` — другая папка кода; по умолчанию основная (`C:\\Coding\\Learning-hub`), даже если скрипт
запущен из рабочей копии ветки: окружением пользуются сервер слоя и задания Windows, а рабочую копию убирают.
Ставится `lh_nlm\\requirements.txt` с ограничениями `setup\\constraints.txt` — одинаково на обеих машинах.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from setup_common import SETUP_DIR, REPO_DIR, Runner, SetupError, code_root, is_ascii, main_wrapper, refuse_in_app, run, say

REQUIRED_PYTHON = (3, 12)
EXCLUDED = ("pip", "setuptools", "wheel")
CONSTRAINTS = SETUP_DIR / "constraints.txt"
VENV_TIMEOUT_S = 300
PIP_TIMEOUT_S = 1200
TESTS_TIMEOUT_S = 1200


def normalize(name: str) -> str:
    """Имя пакета по правилам pip: регистр и `-_.` не различаются."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def parse_pins(text: str) -> Dict[str, str]:
    """Строки `имя==версия` (requirements, constraints, pip freeze) → {нормализованное имя: версия}."""
    pins: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-") or "==" not in line:
            continue
        name, version = line.split("==", 1)
        name = name.split("[", 1)[0]
        pins[normalize(name)] = version.strip()
    return pins


def compare(expected: Dict[str, str], actual: Dict[str, str]) -> Dict[str, list]:
    missing = sorted(n for n in expected if n not in actual)
    extra = sorted(n for n in actual if n not in expected)
    different = sorted((n, expected[n], actual[n]) for n in expected if n in actual and expected[n] != actual[n])
    return {"missing": missing, "extra": extra, "different": different}


def parse_unittest(text: str) -> Dict[str, object]:
    """Итог `python -m unittest`: число тестов, OK ли, сколько пропущено."""
    ran = None
    m = re.search(r"^Ran (\d+) tests?", text, re.M)
    if m:
        ran = int(m.group(1))
    status = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("OK") or line.startswith("FAILED"):
            status = line
            break
    skipped = 0
    if status:
        s = re.search(r"skipped=(\d+)", status)
        if s:
            skipped = int(s.group(1))
    return {"ran": ran, "ok": bool(status and status.startswith("OK")), "skipped": skipped, "status": status or "нет итога"}


def venv_exes(target: Path) -> Tuple[Path, Path]:
    """python и pythonw внутри папки venv."""
    scripts = Path(target) / ("Scripts" if sys.platform == "win32" else "bin")
    exe = ".exe" if sys.platform == "win32" else ""
    return scripts / f"python{exe}", scripts / f"pythonw{exe}"


def venv_paths(root: Path) -> Tuple[Path, Path, Path]:
    """Окружение слоя папки кода: (папка .venv, python, pythonw)."""
    target = Path(root) / ".venv"
    return (target, *venv_exes(target))


def requirements_file(root: Path) -> Path:
    for base in (Path(root), REPO_DIR):
        f = base / "lh_nlm" / "requirements.txt"
        if f.is_file():
            return f
    raise SetupError("Не найден lh_nlm\\requirements.txt ни в папке кода, ни рядом со скриптом")


def install_commands(python_exe: str, root: Path) -> List[List[str]]:
    """Команды создания окружения и установки пакетов — по порядку."""
    target, vpy, _ = venv_paths(root)
    return [
        [python_exe, "-m", "venv", str(target)],
        [str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--prefer-binary",
         "-r", str(requirements_file(root)), "-c", str(CONSTRAINTS)],
    ]


def _expected() -> Dict[str, str]:
    return parse_pins(CONSTRAINTS.read_text(encoding="utf-8"))


def check_venv(root: Path, runner: Runner = run, tests_dir: Optional[Path] = None) -> Tuple[List[str], List[str]]:
    """Проверка окружения: (проблемы, сведения). Пустой список проблем — окружение годно."""
    problems: List[str] = []
    info: List[str] = []
    target, vpy, vpyw = venv_paths(root)
    if not vpy.is_file():
        return [f"окружения нет: {vpy}"], info
    if not vpyw.is_file():
        problems.append(f"нет {vpyw.name} — задания Windows запускают слой без окна через него")
    r = runner([str(vpy), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"])
    version = (r.stdout or "").strip()
    if version != "%d.%d" % REQUIRED_PYTHON:
        problems.append(f"Python окружения {version or '?'}, нужен {'%d.%d' % REQUIRED_PYTHON}")
    else:
        info.append(f"Python {version}: {vpy}")
    r = runner([str(vpy), "-m", "pip", "freeze", "--exclude", "pip", "--exclude", "setuptools", "--exclude", "wheel"])
    diff = compare(_expected(), parse_pins(r.stdout or ""))
    for n in diff["missing"]:
        problems.append(f"не стоит пакет {n}")
    for n in diff["extra"]:
        problems.append(f"лишний пакет {n} (нет в setup\\constraints.txt)")
    for n, want, got in diff["different"]:
        problems.append(f"{n}: стоит {got}, нужна {want}")
    if not any(diff.values()):
        info.append(f"версии совпадают с setup\\constraints.txt ({len(_expected())} пакетов)")
    r = runner([str(vpy), "-m", "pip", "check", "--disable-pip-version-check"])
    if r.returncode != 0:
        text = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
        problems.append("pip check: " + (text[0] if text else f"код {r.returncode}"))
    r = runner([str(vpy), "-c", "import notebooklm, mcp; print('ok')"])
    if (r.stdout or "").strip() != "ok":
        problems.append("не импортируются notebooklm и mcp: " + ((r.stderr or "").strip().splitlines() or ["?"])[-1])
    if tests_dir is not None:
        r = runner([str(vpy), "-m", "unittest", "discover", "-s", "tests"], cwd=Path(tests_dir), timeout=TESTS_TIMEOUT_S)
        res = parse_unittest((r.stderr or "") + "\n" + (r.stdout or ""))
        line = f"автотесты {tests_dir}: {res['ran']} тестов, {res['status']}"
        if not res["ok"] or res["skipped"]:
            problems.append(line + (" — пропуски значат, что окружение неполное (T-16)" if res["skipped"] else ""))
        else:
            info.append(line)
    return problems, info


def create(root: Path, runner: Runner = run, python_exe: Optional[str] = None,
           version: Tuple[int, int] = tuple(sys.version_info[:2])) -> List[str]:  # type: ignore[assignment]
    """Создать окружение или доустановить пакеты. Повтор безопасен: годное окружение не трогается."""
    if tuple(version) != REQUIRED_PYTHON:
        raise SetupError(f"Скрипт запущен Python {'%d.%d' % tuple(version)}; окружение строится на "
                         f"{'%d.%d' % REQUIRED_PYTHON}: запусти `py -{'%d.%d' % REQUIRED_PYTHON} setup\\layer_venv.py create`")
    target, vpy, _ = venv_paths(root)
    out: List[str] = []
    if not is_ascii(target):
        out.append(f"внимание: в пути окружения не только латиница — {target}")
    commands = install_commands(python_exe or sys.executable, root)
    if vpy.is_file():
        problems, _ = check_venv(root, runner)
        if not problems:
            return out + [f"без изменений: окружение годно — {target}"]
        if any(p.startswith("Python окружения") for p in problems):
            raise SetupError(f"Окружение {target} на другом Python — откат `remove --yes`, затем `create`")
        commands = commands[1:]
        out.append("окружение есть, доустанавливаю пакеты: " + "; ".join(problems))
    else:
        out.append(f"создаю окружение {target}")
    for cmd in commands:
        timeout = VENV_TIMEOUT_S if "venv" in cmd[:3] else PIP_TIMEOUT_S
        r = runner(cmd, timeout=timeout)
        if r.returncode != 0:
            tail = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-5:]
            raise SetupError("команда не прошла: " + " ".join(cmd[:4]) + " …\n" + "\n".join(tail))
    problems, info = check_venv(root, runner)
    if problems:
        raise SetupError("окружение создано, но проверка не прошла:\n" + "\n".join(problems))
    return out + info + [f"готово: {target}"]


def remove(root: Path, yes: bool) -> str:
    """Откат: удалить окружение — только своё (`.venv` внутри папки кода, с pyvenv.cfg)."""
    target, _, _ = venv_paths(root)
    if not target.exists():
        return f"без изменений: окружения нет — {target}"
    if target.name != ".venv" or target.parent.resolve() != Path(root).resolve() or not (target / "pyvenv.cfg").is_file():
        raise SetupError(f"{target} — не окружение слоя (нет pyvenv.cfg или не та папка); не удаляю")
    if not yes:
        raise SetupError(f"удаление {target} — подтверди ключом --yes")
    try:
        shutil.rmtree(target)
    except OSError as e:
        raise SetupError(f"не удалось удалить {target}: {e} — закрой Claude Desktop и задания слоя и повтори")
    return f"удалено: {target}"


def freeze_lines(freeze_text: str) -> List[str]:
    lines = []
    for raw in freeze_text.splitlines():
        line = raw.strip()
        if "==" in line and normalize(line.split("==", 1)[0]) not in EXCLUDED:
            lines.append(line)
    return sorted(lines, key=lambda s: normalize(s.split("==", 1)[0]))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="layer_venv", description="Окружение слоя команд lh-nlm")
    p.add_argument("--code-root", help="папка кода (по умолчанию — основная папка репозитория)")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    sub.add_parser("create", help="создать или доустановить окружение")
    s = sub.add_parser("check", help="проверить окружение")
    s.add_argument("--tests", help="папка кода, автотесты которой прогнать этим окружением")
    s = sub.add_parser("remove", help="откат: удалить окружение")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("freeze", help="точные версии проверенного окружения")
    s.add_argument("--from", dest="source", required=True, help="папка проверенного venv")
    s.add_argument("--write", action="store_true", help="записать в setup\\constraints.txt")
    return p


def _main(argv: List[str]) -> int:
    a = _parser().parse_args(argv)
    root = Path(a.code_root) if a.code_root else code_root()
    if a.command == "create":
        refuse_in_app()
        say(*create(root))
        return 0
    if a.command == "check":
        problems, info = check_venv(root, tests_dir=Path(a.tests) if a.tests else None)
        say(*info)
        say(*(f"проблема: {p}" for p in problems))
        say("окружение годно" if not problems else f"проблем: {len(problems)}")
        return 0 if not problems else 1
    if a.command == "remove":
        refuse_in_app()
        say(remove(root, a.yes))
        return 0
    if a.command == "freeze":
        vpy, _ = venv_exes(Path(a.source))
        r = run([str(vpy), "-m", "pip", "freeze"])
        if r.returncode != 0:
            raise SetupError(f"pip freeze не прошёл у {vpy}")
        lines = freeze_lines(r.stdout or "")
        if a.write:
            head = [l for l in CONSTRAINTS.read_text(encoding="utf-8").splitlines() if l.startswith("#")] if CONSTRAINTS.is_file() else []
            CONSTRAINTS.write_text("\n".join(head + lines) + "\n", encoding="utf-8", newline="\n")
            say(f"записано {len(lines)} версий в {CONSTRAINTS}")
        else:
            say(*lines)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main_wrapper(_main))
