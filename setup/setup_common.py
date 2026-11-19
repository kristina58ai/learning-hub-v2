"""Общее для скриптов установки машины (`setup/`): пути, запуск команд, вывод, защита от запуска изнутри Claude.

Скрипты запускаются из обычного терминала: `py -3.12 setup\\<скрипт>.py <команда>`. Только стандартная библиотека,
Python ≥3.10 (AS §5, §14). Модули импортируют `winreg` и `ctypes.windll` только внутри функций — так их можно
импортировать и проверять где угодно.

Почему не изнутри приложения Claude Desktop: приложение из Microsoft Store перенаправляет запись своих процессов
в %LOCALAPPDATA% внутрь пакета (T-18) — установка разъехалась бы по чужим папкам.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Sequence

SETUP_DIR = Path(__file__).resolve().parent
REPO_DIR = SETUP_DIR.parent  # копия кода, откуда запущен скрипт: рабочая копия ветки или основная папка кода

APPMODEL_ERROR_NO_PACKAGE = 15700
LH_LOCAL_NAME = ".learning-hub"  # D-39: папка слоя %USERPROFILE%\.learning-hub

Runner = Callable[..., subprocess.CompletedProcess]


class SetupError(Exception):
    """Отказ шага установки: текст — по-русски, для оператора."""


def utf8_output() -> None:
    """Вывод в UTF-8: консоль и канал Windows иначе портят кириллицу."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def run(cmd: Sequence[str], cwd: Optional[Path] = None, timeout: Optional[float] = None,
        env: Optional[Mapping[str, str]] = None, encoding: str = "utf-8") -> subprocess.CompletedProcess:
    """Запуск команды без окна, вывод — текстом (по умолчанию UTF-8; системные утилиты Windows — `oem`)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, timeout=timeout,
                          env=dict(env) if env is not None else None, capture_output=True, text=True,
                          encoding=encoding, errors="replace", creationflags=flags)


def _codec_or_utf8(name: str) -> str:
    import codecs
    try:
        codecs.lookup(name)
        return name
    except LookupError:
        return "utf-8"


def oem_encoding() -> str:
    """Кодировка вывода консольных утилит Windows в канал (whoami, schtasks): «oem» (cp866), вне Windows — utf-8."""
    return _codec_or_utf8("oem")


def ansi_encoding() -> str:
    """wevtutil пишет в канал в кодировке ANSI (cp1251): «mbcs», вне Windows — utf-8."""
    return _codec_or_utf8("mbcs")


def code_root(start: Path = REPO_DIR, runner: Runner = run) -> Path:
    """Основная папка кода, а не рабочая копия ветки: родитель общего `.git`.

    Сервер слоя и задания Windows должны смотреть в основную папку (`C:\\Coding\\Learning-hub`): рабочую копию
    убирают после слияния ветки. Без git — папка, откуда запущен скрипт.
    """
    try:
        r = runner(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=start)
    except (OSError, subprocess.SubprocessError):
        return Path(start)
    if r.returncode == 0 and (r.stdout or "").strip():
        git_dir = Path(r.stdout.strip())
        if git_dir.name == ".git":
            return git_dir.parent
    return Path(start)


def user_profile() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def lh_local_default() -> Path:
    """Папка слоя по решению D-39: журнал, реестр заказов, выгрузка, копии настроек."""
    return user_profile() / LH_LOCAL_NAME


def in_app_package() -> bool:
    """True — процесс запущен приложением из Microsoft Store (MSIX): у него есть «пакет»."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        length = wintypes.UINT(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return False
    return rc != APPMODEL_ERROR_NO_PACKAGE


def refuse_in_app(check: Callable[[], bool] = in_app_package) -> None:
    if check():
        raise SetupError("Скрипт запущен изнутри приложения Claude Desktop: оно перенаправит запись в свой пакет. "
                         "Запусти его из обычного терминала (PowerShell, cmd или Claude Code в терминале).")


def is_ascii(path: Path) -> bool:
    try:
        str(path).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def say(*lines: str) -> None:
    for line in lines:
        print(line)


def main_wrapper(fn: Callable[[List[str]], int], argv: Optional[List[str]] = None) -> int:
    """Единый вход скриптов: вывод UTF-8, отказ шага — текст и код 1 (неверный вызов — 2 у argparse)."""
    utf8_output()
    try:
        return fn(list(sys.argv[1:] if argv is None else argv))
    except SetupError as e:
        print(f"отказ: {e}", file=sys.stderr)
        return 1
