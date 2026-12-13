"""Регистрация сервера слоя `lh-nlm` в настройках Claude Desktop (AS §12.2; T-06, T-18; D-38, D-39).

    py -3.12 setup\\claude_mcp.py find                        где лежит файл настроек приложения
    py -3.12 setup\\claude_mcp.py ps                          процессы приложения Claude Desktop (не Claude Code)
    py -3.12 setup\\claude_mcp.py show [--config ФАЙЛ]        запись lh-nlm в настройках
    py -3.12 setup\\claude_mcp.py add --data ПАПКА [--config ФАЙЛ] [--timeout 600]   добавить или обновить запись
    py -3.12 setup\\claude_mcp.py remove [--config ФАЙЛ] [--timeout 600]             откат: убрать только свою запись
    py -3.12 setup\\claude_mcp.py diff --config A --with B     чем отличаются два файла настроек

Приложение из Microsoft Store держит настройки в `%LOCALAPPDATA%\\Claude-Data\\claude_<id>\\claude_desktop_config.json`
(обычная установка — `%APPDATA%\\Claude\\`) и, пока открыто, переписывает файл целиком из памяти (T-06). Поэтому
настоящий файл правится только при полностью закрытом приложении: скрипт ждёт, пока завершатся процессы
`claude.exe` из `WindowsApps\\Claude_*` (Claude Code в терминале — тоже claude.exe, его отсекает путь), снимает копию
в папку слоя, меняет только `mcpServers["lh-nlm"]` и пишет файл атомарно в том же виде (отступ 2, без перевода
строки в конце). С `--config <копия>` — без ожидания: для проверки на копии и тестов.

Запись сервера: python.exe окружения слоя, `-m lh_nlm.server` (stdio), env — `PYTHONPATH` (основная папка кода:
пакета нет, `-I` не используется), `LH_DATA`, `LH_LOCAL` (явно: передаёт ли приложение окружение пользователя,
не проверено) и `LH_FEED_CMD`, если переменная уже записана установщиком ленты. Поле рабочей папки не пишется —
в формате настроек его нет.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from setup_common import SetupError, code_root, lh_local_default, main_wrapper, refuse_in_app, say

SERVER = "lh-nlm"
CONFIG_NAME = "claude_desktop_config.json"
APP_PATH_MARKS = ("\\windowsapps\\claude_", "\\anthropicclaude\\")
WAIT_STEP_S = 2.0


def candidates(localappdata: Optional[Path] = None, appdata: Optional[Path] = None) -> List[Path]:
    """Файлы настроек приложения на этой машине: версия из Store, затем обычная установка."""
    la = Path(localappdata or os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    ra = Path(appdata or os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    found = sorted((la / "Claude-Data").glob(f"claude_*/{CONFIG_NAME}"))
    plain = ra / "Claude" / CONFIG_NAME
    if plain.is_file():
        found.append(plain)
    return found


def find_config(localappdata: Optional[Path] = None, appdata: Optional[Path] = None) -> Path:
    found = candidates(localappdata, appdata)
    if len(found) == 1:
        return found[0]
    if not found:
        raise SetupError("файл настроек Claude Desktop не найден — приложение не запускалось? Укажи --config")
    raise SetupError("найдено несколько файлов настроек: " + "; ".join(map(str, found)) + " — укажи --config")


def is_app_process(image_path: str) -> bool:
    """claude.exe самого приложения (Store или обычная установка), а не Claude Code из терминала."""
    p = (image_path or "").replace("/", "\\").lower()
    return p.endswith("\\claude.exe") and any(mark in p for mark in APP_PATH_MARKS)


def process_images() -> List[Tuple[int, str]]:
    """(pid, полный путь) всех процессов claude.exe — через Toolhelp32 и QueryFullProcessImageNameW."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
    out: List[Tuple[int, str]] = []
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise SetupError("не удалось получить список процессов")
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == "claude.exe":
                path = ""
                h = k32.OpenProcess(0x1000, False, entry.th32ProcessID)
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        size = wintypes.DWORD(len(buf))
                        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                            path = buf.value
                    finally:
                        k32.CloseHandle(h)
                out.append((int(entry.th32ProcessID), path))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def app_processes(images: Callable[[], List[Tuple[int, str]]] = process_images) -> List[Tuple[int, str]]:
    return [(pid, path) for pid, path in images() if is_app_process(path)]


def wait_closed(list_fn: Callable[[], List[Tuple[int, str]]], timeout_s: float,
                sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                notify: Callable[[str], None] = say) -> None:
    """Ждать, пока приложение полностью закроется (вместе с треем); не дождались — отказ, файл не тронут."""
    deadline = clock() + timeout_s
    told = False
    while True:
        alive = list_fn()
        if not alive:
            return
        if not told:
            notify(f"жду закрытия Claude Desktop ({len(alive)} процессов): закрой приложение полностью, включая значок "
                   f"в трее; Claude Code в терминале закрывать не нужно")
            told = True
        if clock() >= deadline:
            raise SetupError(f"Claude Desktop не закрылся за {int(timeout_s)} с — файл настроек не тронут")
        sleep(WAIT_STEP_S)


def server_entry(root: Path, data: Path, local: Path, feed: Optional[str] = None) -> Dict[str, object]:
    root = Path(root)
    env = {"PYTHONPATH": str(root), "LH_DATA": str(Path(data)), "LH_LOCAL": str(Path(local))}
    if feed:
        env["LH_FEED_CMD"] = feed
    return {"command": str(root / ".venv" / "Scripts" / "python.exe"),
            "args": ["-m", "lh_nlm.server"], "env": env}


def read_config(path: Path) -> Dict[str, object]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise SetupError(f"нет файла настроек: {path}")
    except (ValueError, UnicodeDecodeError) as e:
        raise SetupError(f"файл настроек не разобран ({e}) — не трогаю: {path}")
    if not isinstance(data, dict):
        raise SetupError(f"в файле настроек не объект JSON — не трогаю: {path}")
    return data


def dumps(cfg: Dict[str, object]) -> str:
    """Тот же вид, что пишет приложение: отступ 2, без экранирования кириллицы, без перевода строки в конце."""
    return json.dumps(cfg, indent=2, ensure_ascii=False)


def merge_add(cfg: Dict[str, object], entry: Dict[str, object]) -> Tuple[Dict[str, object], bool]:
    new = json.loads(json.dumps(cfg))
    servers = new.get("mcpServers")
    if servers is None:
        servers = new["mcpServers"] = {}
    if not isinstance(servers, dict):
        raise SetupError("mcpServers в настройках — не объект; не трогаю")
    changed = servers.get(SERVER) != entry
    servers[SERVER] = entry
    return new, changed


def merge_remove(cfg: Dict[str, object]) -> Tuple[Dict[str, object], bool]:
    new = json.loads(json.dumps(cfg))
    servers = new.get("mcpServers")
    if not isinstance(servers, dict) or SERVER not in servers:
        return new, False
    del servers[SERVER]
    if not servers:
        del new["mcpServers"]
    return new, True


def backup(path: Path, local: Path, now: Optional[dt.datetime] = None) -> Path:
    stamp = (now or dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
    dest = Path(local) / "setup" / "backups" / f"claude_desktop_config.{stamp}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


def write_config(path: Path, cfg: Dict[str, object]) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".lh-setup.tmp")
    tmp.write_text(dumps(cfg), encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    if read_config(path) != cfg:
        raise SetupError(f"после записи файл не совпал с ожидаемым: {path} — копия есть в папке слоя")


def change(path: Path, op: Callable[[Dict[str, object]], Tuple[Dict[str, object], bool]], real: bool,
           local: Path, timeout_s: float, list_fn: Callable[[], List[Tuple[int, str]]] = app_processes,
           sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> List[str]:
    """Общий ход add/remove: (ожидание закрытия) → копия → слияние → (повторная проверка) → атомарная запись."""
    if real:
        wait_closed(list_fn, timeout_s, sleep, clock)
    cfg = read_config(path)
    new, changed = op(cfg)
    if not changed:
        return [f"без изменений: {path}"]
    saved = backup(path, local)
    if real and list_fn():
        raise SetupError("Claude Desktop снова запущен — файл не тронут; закрой приложение и повтори")
    write_config(path, new)
    return [f"копия: {saved}", f"записано: {path}"]


def diff(a: object, b: object, prefix: str = "") -> List[str]:
    """Пути, которыми различаются два JSON: + добавлено, - убрано, ~ изменено."""
    if isinstance(a, dict) and isinstance(b, dict):
        out: List[str] = []
        for k in a:
            if k not in b:
                out.append(f"- {prefix}{k}")
        for k in b:
            if k not in a:
                out.append(f"+ {prefix}{k}")
            else:
                out.extend(diff(a[k], b[k], f"{prefix}{k}."))
        return out
    return [] if a == b else [f"~ {prefix.rstrip('.')}"]


def _is_real(path: Path) -> bool:
    try:
        return any(Path(path).resolve() == c.resolve() for c in candidates())
    except OSError:
        return False


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="claude_mcp", description="Сервер слоя lh-nlm в настройках Claude Desktop")
    p.add_argument("--code-root", help="папка кода (по умолчанию — основная папка репозитория)")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    sub.add_parser("find")
    sub.add_parser("ps")
    s = sub.add_parser("show")
    s.add_argument("--config")
    s = sub.add_parser("add")
    s.add_argument("--data", required=True, help="папка данных хаба (LH_DATA)")
    s.add_argument("--config")
    s.add_argument("--timeout", type=float, default=600)
    s = sub.add_parser("remove")
    s.add_argument("--config")
    s.add_argument("--timeout", type=float, default=600)
    s = sub.add_parser("diff")
    s.add_argument("--config", required=True)
    s.add_argument("--with", dest="other", required=True)
    return p


def _main(argv: List[str]) -> int:
    a = _parser().parse_args(argv)
    if a.command == "find":
        found = candidates()
        say(*(map(str, found)) if found else ["файл настроек Claude Desktop не найден"])
        return 0 if len(found) == 1 else 1
    if a.command == "ps":
        procs = process_images()
        for pid, path in procs:
            say(f"{pid:>7}  {'приложение' if is_app_process(path) else 'не приложение':<14} {path or '(путь недоступен)'}")
        say(f"процессов приложения: {sum(1 for _, p in procs if is_app_process(p))}")
        return 0
    if a.command == "diff":
        lines = diff(read_config(Path(a.config)), read_config(Path(a.other)))
        say(*(lines or ["одинаковые"]))
        return 0
    path = Path(a.config) if a.config else find_config()
    if a.command == "show":
        servers = read_config(path).get("mcpServers") or {}
        entry = servers.get(SERVER) if isinstance(servers, dict) else None
        say(f"файл: {path}", json.dumps(entry, indent=2, ensure_ascii=False) if entry else f"записи {SERVER} нет")
        return 0
    refuse_in_app()
    real = _is_real(path)
    local = lh_local_default()
    if a.command == "add":
        root = Path(a.code_root) if a.code_root else code_root()
        data = Path(a.data)
        checks = [(root / ".venv" / "Scripts" / "python.exe", "окружение слоя (layer_venv.py create)"),
                  (root / "lh_nlm" / "server.py", "код слоя в папке кода"),
                  (data / ".git", "папка данных — git-репозиторий")]
        for f, what in checks:
            if not f.exists():
                raise SetupError(f"нет: {what} — {f}")
        for f, what in ((data / ".machine", "имя машины (lh init --machine)"), (root / "lh", "расписание lh в папке кода")):
            if not f.exists():
                say(f"внимание: нет {what} — {f}")
        from feed_env import current as feed_current
        say(*change(path, lambda cfg: merge_add(cfg, server_entry(root, data, local, feed_current())),
                    real, local, a.timeout))
        if real:
            say("запусти Claude Desktop: сервер lh-nlm появится в новых чатах и в Cowork")
        return 0
    if a.command == "remove":
        say(*change(path, merge_remove, real, local, a.timeout))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main_wrapper(_main))
