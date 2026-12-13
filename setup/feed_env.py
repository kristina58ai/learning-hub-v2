"""Переменная пользователя LH_FEED_CMD — команда ленты Горнила (D-53).

Значение — JSON-список аргументов, в реестре пользователя, как LH_LOCAL. В репозиторий кода не пишется.
Запись сервера lh-nlm забирает его отсюда, когда установщик обновляет настройки приложения.
"""
from __future__ import annotations

import argparse
import json
import shlex
from pathlib import Path
from typing import Callable, List, Optional

from setup_common import SetupError, lh_local_default, main_wrapper, refuse_in_app, say
from user_env import REG_EXPAND_SZ, Registry, broadcast_environment

NAME = "LH_FEED_CMD"
PREVIOUS = Path("setup") / "feed-env-previous.json"


def normalize(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise SetupError("нужна команда Горнила, например: python -m gornilo")
    if raw.startswith("["):
        try:
            parts = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SetupError("LH_FEED_CMD — JSON-список аргументов или строка команды") from exc
    else:
        parts = [part.strip().strip('"') for part in shlex.split(raw, posix=False)]
        parts = [part for part in parts if part]
    if not isinstance(parts, list) or not parts or not all(isinstance(part, str) and part.strip() for part in parts):
        raise SetupError("LH_FEED_CMD — список непустых строк")
    return json.dumps([part.strip() for part in parts], ensure_ascii=False)


def current(reg: Optional[Registry] = None) -> Optional[str]:
    found = (reg or Registry()).get(NAME)
    return found[0] if found else None


def set_value(reg: Registry, raw: str, force: bool, notify: Callable[[], bool] = broadcast_environment,
              local: Optional[Path] = None) -> List[str]:
    local = local or lh_local_default()
    value = normalize(raw)
    found = reg.get(NAME)
    if found is not None and found[0] == value:
        return [f"без изменений: {NAME} уже эта команда"]
    notes: List[str] = []
    if found is not None:
        if not force:
            raise SetupError(f"{NAME} уже задана — перезапись только с --force")
        prev = local / PREVIOUS
        prev.parent.mkdir(parents=True, exist_ok=True)
        prev.write_text(json.dumps({"name": NAME, "value": found[0], "kind": found[1]}, ensure_ascii=False),
                        encoding="utf-8")
        notes.append("прежнее значение сохранено в папке слоя")
    reg.set(NAME, value, REG_EXPAND_SZ)
    notify()
    return notes + [f"записано: {NAME}", "новые окна увидят её; открытые — после перезапуска"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="feed_env", description="Переменная пользователя LH_FEED_CMD")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show")
    set_cmd = sub.add_parser("set")
    set_cmd.add_argument("command_line", help="команда Горнила: строка или JSON-список")
    set_cmd.add_argument("--force", action="store_true")
    return parser


def _main(argv: List[str]) -> int:
    args = _parser().parse_args(argv)
    reg = Registry()
    if args.command == "show":
        found = current(reg)
        say(f"реестр пользователя: {NAME} = {found or '— не задана'}")
        return 0
    refuse_in_app()
    say(*set_value(reg, args.command_line, args.force))
    return 0


if __name__ == "__main__":
    main_wrapper(_main)
