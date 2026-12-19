"""Командная строка слоя — те же команды, что у MCP-сервера, для заданий Windows (AS §3.1 C5) и проверки руками:

    python -m lh_nlm health
    python -m lh_nlm deck 2026-11-17 --due-file due.json
    python -m lh_nlm auth_refresh

Ответ — единый JSON в stdout (UTF-8); код выхода 0 — ok, 1 — ошибка слоя, 2 — неверный вызов.
Имена команд можно писать и через дефис (auth-refresh).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Callable, List, Optional

from .commands import Layer
from .config import quiet_libraries
from .response import err


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lh-nlm", description="Слой команд Learning-hub к NotebookLM")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    sub.add_parser("health", help="VPN, вход, лимит")
    s = sub.add_parser("notebook_ensure", help="найти или создать блокнот курса")
    s.add_argument("course")
    s = sub.add_parser("source_add", help="добавить одобренный источник (ссылка или файл)")
    s.add_argument("course")
    s.add_argument("target")
    s = sub.add_parser("conspect_save", help="конспект заметкой в блокнот курса")
    s.add_argument("course")
    s.add_argument("topic")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--text-file")
    s.add_argument("--day", help="ГГГГ-ММ-ДД, по умолчанию сегодня")
    s = sub.add_parser("materials", help="тест и майнд-карта по теме (заказ / проверка)")
    s.add_argument("course")
    s.add_argument("topic")
    s = sub.add_parser("deck", help="колоды по курсам на дату (заказ / проверка)")
    s.add_argument("day", nargs="?", help="ГГГГ-ММ-ДД, по умолчанию сегодня")
    s.add_argument("--due-file", help="JSON [{course, topics}] вместо lh due")
    sub.add_parser("outbox_flush", help="отправить конспекты из очереди")
    s = sub.add_parser("export", help="выгрузить блокнот курса в локальную папку")
    s.add_argument("course")
    sub.add_parser("feed_summary", help="сводка ленты по подписке learning-hub")
    s = sub.add_parser("feed_knowledge", help="общие утверждённые факты для занятий")
    s.add_argument("--id", dest="identifier", default="")
    s.add_argument("--project", default="")
    s.add_argument("--topic", default="")
    s = sub.add_parser("knowledge_submit", help="отправить карточку факта")
    s.add_argument("--file", type=Path, required=True)
    s = sub.add_parser("feed_take", help="отметка «взято как задание»")
    s.add_argument("event")
    s = sub.add_parser("feed_untake", help="отмена отметки «взято»")
    s.add_argument("event")
    s = sub.add_parser("feed_calendar", help="запись календаря: срок проекта или отложенный тест")
    s.add_argument("--course", required=True)
    s.add_argument("--kind", required=True, choices=("срок", "тест"))
    s.add_argument("--date", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--link", default="")
    sub.add_parser("sync_pull", help="взять свежие данные хаба с GitHub")
    sub.add_parser("sync_push", help="отправить данные хаба на GitHub")
    sub.add_parser("auth_refresh", help="продлить вход в Google")
    return p


async def _dispatch(layer: Layer, a: argparse.Namespace) -> dict:
    c = a.command
    if c == "health":
        return await layer.health()
    if c == "notebook_ensure":
        return await layer.notebook_ensure(a.course)
    if c == "source_add":
        return await layer.source_add(a.course, a.target)
    if c == "conspect_save":
        if a.text is not None:
            text = a.text
        else:
            try:
                text = Path(a.text_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                return err("library", f"Файл конспекта не прочитан: {e}", retry=False)
        return await layer.conspect_save(a.course, a.topic, text, a.day)
    if c == "materials":
        return await layer.materials(a.course, a.topic)
    if c == "deck":
        return await layer.deck(a.day, a.due_file)
    if c == "outbox_flush":
        return await layer.outbox_flush()
    if c == "export":
        return await layer.export(a.course)
    if c == "feed_summary":
        return await layer.feed_summary()
    if c == "feed_knowledge":
        return await layer.feed_knowledge(a.identifier, a.project, a.topic)
    if c == "knowledge_submit":
        try:
            card = json.loads(a.file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return err("library", "JSON-файл карточки не читается", retry=False)
        return await layer.knowledge_submit(card)
    if c == "feed_take":
        return await layer.feed_take(a.event)
    if c == "feed_untake":
        return await layer.feed_untake(a.event)
    if c == "feed_calendar":
        return await layer.feed_calendar(a.course, a.kind, a.date, a.title, a.link)
    if c == "sync_pull":
        return await layer.sync_pull()
    if c == "sync_push":
        return await layer.sync_push()
    if c == "auth_refresh":
        return await layer.auth_refresh()
    raise SystemExit(2)


async def _run(layer: Layer, a: argparse.Namespace) -> dict:
    try:
        return await _dispatch(layer, a)
    finally:
        await layer.close()


def main(argv: Optional[List[str]] = None, layer_factory: Optional[Callable[[], Layer]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not argv[0].startswith("-"):
        argv[0] = argv[0].replace("-", "_")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    a = _parser().parse_args(argv)
    quiet_libraries()
    layer = layer_factory() if layer_factory else Layer()
    response = asyncio.run(_run(layer, a))
    print(json.dumps(response, ensure_ascii=False, indent=1, default=str))
    return 0 if response.get("ok") else 1
