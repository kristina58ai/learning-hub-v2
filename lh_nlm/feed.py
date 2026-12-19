"""Переходник к командной строке Горнила (D-53, D-63).

Команда — переменная пользователя `LH_FEED_CMD`: JSON-список аргументов
(`["python", "-m", "gornilo"]`) или строка в кавычках. Хаб `learning-hub` прописан здесь
и параметром не передаётся. В каждом ответе сверяются возможности. Отказ `private`
не попадает в журнал: ни текст Горнила, ни имя проекта.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence

from .config import get_logger

HUB = "learning-hub"
ENV = "LH_FEED_CMD"
NEEDED = ("summary-hub", "take", "untake", "announce-hub", "names-private", "calendar-entry-hub")
SUMMARY_TIMEOUT_S = 10.0
ANNOUNCE_TIMEOUT_S = 15.0
MARK_TIMEOUT_S = 15.0
NAMES_TIMEOUT_S = 10.0
CALENDAR_TIMEOUT_S = 10.0
SYNC_BUDGET_S = 75.0  # git и вызовы ленты вместе короче 80 с (F-04)

Runner = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]


class FeedDown(Exception):
    """Лента недоступна: нет команды, не запустилась, не ответила, код отстал."""

    def __init__(self, message_ru: str):
        self.message_ru = message_ru
        super().__init__(message_ru)


class FeedPrivate(Exception):
    """Отказ private. В тексте исключения нет сообщения Горнила."""

    def __init__(self) -> None:
        super().__init__("лента отказала без подробностей")


class FeedRefused(Exception):
    """Горнило ответило отказом, это не private и не обрыв связи."""

    def __init__(self, kind: str, message_ru: str):
        self.kind = kind
        self.message_ru = message_ru
        super().__init__(message_ru)


@dataclass
class Reply:
    data: dict = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    version: str = ""
    capabilities: tuple = ()


def _note(text: str) -> None:
    get_logger().info(text)


def command() -> List[str]:
    """Аргументы запуска Горнила из `LH_FEED_CMD`. Нет переменной — лента на машине не настроена."""
    raw = os.environ.get(ENV, "").strip()
    if not raw:
        raise FeedDown("На этой машине лента не настроена: нет переменной LH_FEED_CMD")
    if raw.startswith("["):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise FeedDown("LH_FEED_CMD — JSON-список аргументов или строка команды") from exc
        if not isinstance(data, list) or not data or not all(isinstance(x, str) and x.strip() for x in data):
            raise FeedDown("LH_FEED_CMD — JSON-список непустых строк")
        return [x.strip() for x in data]
    parts = [p.strip().strip('"') for p in shlex.split(raw, posix=False)]
    parts = [p for p in parts if p]
    if not parts:
        raise FeedDown("LH_FEED_CMD пуста")
    return parts


def _spawn(cmd: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    kwargs: dict = dict(stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=timeout)
    if os.name == "nt":
        kwargs["creationflags"] = flags
    try:
        return subprocess.run(list(cmd), **kwargs)
    except subprocess.TimeoutExpired:
        _note("лента: не ответила вовремя")
        raise FeedDown("Лента не ответила вовремя — повтори позже") from None
    except FileNotFoundError:
        _note("лента: команда не запустилась")
        raise FeedDown("Лента не запустилась — проверь переменную LH_FEED_CMD") from None


def call(args: Sequence[str], timeout: float, runner: Optional[Runner] = None, *,
         required: Sequence[str] = NEEDED) -> Reply:
    """Один вызов `--json`. `runner` подменяет процесс в тестах."""
    cmd = [*command(), *args, "--json"]
    run = runner or _spawn
    try:
        done = run(cmd, timeout)
    except FeedDown:
        raise
    except subprocess.TimeoutExpired:
        _note("лента: не ответила вовремя")
        raise FeedDown("Лента не ответила вовремя — повтори позже") from None
    stdout = done.stdout or ""
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        _note("лента: ответ не JSON")
        raise FeedDown("Лента ответила не тем форматом") from None
    if not isinstance(payload, dict):
        _note("лента: ответ не JSON")
        raise FeedDown("Лента ответила не тем форматом")
    error = payload.get("error") if payload.get("ok") is not True else None
    if isinstance(error, dict) and error.get("kind") == "private":
        _note("лента: отказ private")
        raise FeedPrivate()
    caps = payload.get("capabilities")
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise FeedDown("Лента не сообщила свои возможности — код отстал, нужен git pull Горнила")
    missing = [name for name in required if name not in caps]
    if missing:
        raise FeedDown("Лента не умеет: " + ", ".join(missing) + " — код отстал, нужен git pull Горнила")
    if payload.get("ok") is not True:
        kind = error.get("kind") if isinstance(error, dict) else ""
        _note(f"лента: отказ {kind or 'неизвестный'}")
        message = error.get("message") if isinstance(error, dict) and isinstance(error.get("message"), str) else ""
        raise FeedRefused(str(kind or "store"), message or "лента отклонила вызов")
    data = payload.get("data")
    warnings = payload.get("warnings") or []
    return Reply(
        data=data if isinstance(data, dict) else {},
        warnings=[w for w in warnings if isinstance(w, str)],
        version=str(payload.get("version") or ""),
        capabilities=tuple(caps),
    )


def summary(runner: Optional[Runner] = None) -> Reply:
    return call(["summary", "--hub", HUB], SUMMARY_TIMEOUT_S, runner)



def knowledge(identifier: str = "", project: str = "", topic: str = "",
              runner: Optional[Runner] = None) -> dict:
    args = ["knowledge", "get" if identifier else "list", "--hub", HUB, "--purpose", "internal"]
    for flag, value in (("--id", identifier), ("--project", project), ("--topic", topic)):
        if value:
            args.append(f"{flag}={value}")
    reply = call(args, SUMMARY_TIMEOUT_S + 2, runner, required=("knowledge-registry",))
    data = reply.data
    if (data.get("hub") != HUB or data.get("purpose") != "internal" or not isinstance(data.get("facts"), list)
            or not isinstance(data.get("snapshot"), str)):
        raise FeedDown("Реестр знаний ответил не тем режимом чтения")
    facts = []
    for fact in data["facts"]:
        if not isinstance(fact, dict) or not isinstance(fact.get("id"), str):
            continue
        if identifier and fact["id"] != identifier or fact.get("project") not in (None, project or None):
            continue
        if fact.get("status") != "verified":
            fact = {k: v for k, v in fact.items() if k != "value"}
        facts.append(fact)
    return {**data, "facts": facts, "warnings": reply.warnings}



def knowledge_submit(card: dict, runner: Optional[Runner] = None) -> dict:
    """Pass the card locally to the pending queue and return only its receipt."""
    if not isinstance(card, dict):
        raise FeedRefused("invalid", "Карточка должна быть объектом JSON")
    try:
        raw = json.dumps(card, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise FeedRefused("invalid", "Карточка не соответствует формату JSON") from None
    if len(raw) > 64 * 1024:
        raise FeedRefused("invalid", "Карточка больше 64 КБ")
    try:
        with tempfile.TemporaryDirectory(prefix="fact-card-") as folder:
            path = Path(folder) / "card.json"
            path.write_bytes(raw)
            reply = call(["knowledge", "submit", "--hub", HUB, "--file", str(path)], 12, runner,
                         required=("knowledge-inbox",))
    except OSError:
        raise FeedDown("Не удалось передать карточку в очередь") from None
    result = reply.data
    identifier = result.get("id")
    if (result.get("status") != "received" or not isinstance(identifier, str) or len(identifier) != 64
            or any(char not in "0123456789abcdef" for char in identifier)):
        raise FeedDown("Реестр не вернул номер входящей карточки")
    return {"id": identifier, "status": "received", "duplicate": result.get("duplicate") is True}


def take(event: str, runner: Optional[Runner] = None) -> Reply:
    return call(["take", "--hub", HUB, "--event", event, "--as", "задание"], MARK_TIMEOUT_S, runner)


def untake(event: str, runner: Optional[Runner] = None) -> Reply:
    return call(["untake", "--hub", HUB, "--event", event], MARK_TIMEOUT_S, runner)


def announce(path: str, runner: Optional[Runner] = None) -> Reply:
    return call(["announce", "--hub", HUB, "--file", path], ANNOUNCE_TIMEOUT_S, runner)


def private_names(runner: Optional[Runner] = None) -> List[str]:
    reply = call(["names", "--private"], NAMES_TIMEOUT_S, runner)
    names = reply.data.get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise FeedDown("Лента не отдала список приватных имён")
    return list(names)


def calendar_entry(day: str, title: str, link: str = "", runner: Optional[Runner] = None) -> Reply:
    args = ["calendar", "entry", "--hub", HUB, "--date", day, "--title", title]
    if link:
        args.extend(["--link", link])
    return call(args, CALENDAR_TIMEOUT_S, runner)


def hits_private(text: str, names: Sequence[str]) -> bool:
    """Имя из списка встречается в тексте. Само имя наружу не возвращается."""
    if not text or not names:
        return False
    folded = text.casefold()
    return any(name and name.casefold() in folded for name in names)


def as_layer_down(exc: FeedDown) -> Any:
    """Отказ «лента недоступна» в виде ошибки слоя. Импорт здесь, чтобы модуль не тянул цикл на старте."""
    from .response import LayerError

    return LayerError("unavailable", exc.message_ru, retry=True)
