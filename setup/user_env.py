"""Папка слоя (D-39): переменная пользователя `LH_LOCAL` = `%USERPROFILE%\\.learning-hub`.

    py -3.12 setup\\user_env.py show                 что сейчас в реестре пользователя и в этом процессе
    py -3.12 setup\\user_env.py set [--force]        записать LH_LOCAL; другое значение — только с --force (прежнее сохраняется)
    py -3.12 setup\\user_env.py unset [--force]      откат: убрать LH_LOCAL (или вернуть прежнее значение)

Значение лежит в `HKCU\\Environment` (тип REG_EXPAND_SZ, как TEMP) — его видят задания Windows, командная строка и
новые окна; уже открытые окна — нет. В записи сервера в Claude Desktop LH_LOCAL ставится ещё и явно
(`claude_mcp.py`). Папку данных (`LH_DATA`) этот скрипт не трогает: глобальной она не делается (D-39).
Сама папка слоя при откате не удаляется — в ней журнал, заказы и выгрузки.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from setup_common import SetupError, lh_local_default, main_wrapper, refuse_in_app, say

NAME = "LH_LOCAL"
VALUE = "%USERPROFILE%\\" + ".learning-hub"  # хранится нераскрытым: на ПК другой профиль (§15.1)
REG_EXPAND_SZ = 2
PREVIOUS_FILE = Path("setup") / "env-previous.json"  # внутри папки слоя


class Registry:
    """Чтение и запись `HKCU\\Environment` (подменяется в тестах)."""

    def get(self, name: str) -> Optional[Tuple[str, int]]:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as k:
                value, kind = winreg.QueryValueEx(k, name)
                return str(value), int(kind)
        except FileNotFoundError:
            return None

    def set(self, name: str, value: str, kind: int) -> None:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, kind, value)

    def delete(self, name: str) -> None:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)


def broadcast_environment() -> bool:
    """Сказать Windows, что окружение пользователя сменилось (новые окна и Проводник увидят сразу)."""
    try:
        import ctypes
        from ctypes import wintypes
        result = wintypes.DWORD(0)
        ok = ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(result))
        return bool(ok)
    except (OSError, AttributeError):
        return False


def _previous_path(local: Path) -> Path:
    return local / PREVIOUS_FILE


def set_value(reg: Registry, force: bool, notify: Callable[[], bool] = broadcast_environment,
              local: Optional[Path] = None) -> List[str]:
    local = local or lh_local_default()
    current = reg.get(NAME)
    if current is not None and current[0] == VALUE:
        (local / "logs").mkdir(parents=True, exist_ok=True)
        return [f"без изменений: {NAME} = {VALUE}"]
    out: List[str] = []
    if current is not None:
        if not force:
            raise SetupError(f"{NAME} уже задана другим значением: {current[0]} — перезапись только с --force")
        prev = _previous_path(local)
        prev.parent.mkdir(parents=True, exist_ok=True)
        prev.write_text(json.dumps({"name": NAME, "value": current[0], "kind": current[1]}, ensure_ascii=False),
                        encoding="utf-8")
        out.append(f"прежнее значение сохранено: {prev}")
    reg.set(NAME, VALUE, REG_EXPAND_SZ)
    (local / "logs").mkdir(parents=True, exist_ok=True)
    notify()
    return out + [f"записано: {NAME} = {VALUE} ({local})", "новые окна и задания увидят её; открытые окна — нет"]


def unset_value(reg: Registry, force: bool, notify: Callable[[], bool] = broadcast_environment,
                local: Optional[Path] = None) -> List[str]:
    local = local or lh_local_default()
    current = reg.get(NAME)
    prev_file = _previous_path(local)
    if current is None:
        return [f"без изменений: {NAME} не задана"]
    if current[0] != VALUE and not force:
        raise SetupError(f"{NAME} = {current[0]} — это не наше значение; убрать только с --force")
    if prev_file.is_file():
        prev = json.loads(prev_file.read_text(encoding="utf-8"))
        reg.set(NAME, prev["value"], int(prev["kind"]))
        prev_file.unlink()
        notify()
        return [f"возвращено прежнее: {NAME} = {prev['value']}"]
    reg.delete(NAME)
    notify()
    return [f"убрано: {NAME} (папка {local} не удалялась)"]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="user_env", description="Переменная пользователя LH_LOCAL — папка слоя")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    sub.add_parser("show")
    s = sub.add_parser("set")
    s.add_argument("--force", action="store_true")
    s = sub.add_parser("unset")
    s.add_argument("--force", action="store_true")
    return p


def _main(argv: List[str]) -> int:
    import os
    a = _parser().parse_args(argv)
    reg = Registry()
    if a.command == "show":
        current = reg.get(NAME)
        say(f"реестр пользователя: {NAME} = {current[0] if current else '— не задана'}",
            f"этот процесс: {NAME} = {os.environ.get(NAME) or '—'}",
            f"папка слоя по решению D-39: {lh_local_default()}")
        return 0
    refuse_in_app()
    if a.command == "set":
        say(*set_value(reg, a.force))
        return 0
    if a.command == "unset":
        say(*unset_value(reg, a.force))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main_wrapper(_main))
