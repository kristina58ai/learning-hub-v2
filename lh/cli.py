"""Команда `lh` (AS §7.4; D-36): `python -m lh <команда> …`, ответ — JSON в stdout (UTF-8).

    today [--date Д]                     план учебного дня
    minitest <курс> [--date Д] [--extended|--normal]
    record <тип> [--course К] [--topic Т] [--data JSON] [--ts ВРЕМЯ]
    due <дата> [--json]                  темы для колоды (контракт слоя команд, D-29)
    status <курс> [--date Д]             состояние курса
    set <курс> <поле> <значение>         правка заголовка файла курса (номер блокнота — D-28)
    init [--machine ИМЯ]                 каркас папки данных
    project open|pass                    итоговый проект: завести и один раз сдать

Ответ `{ok: true, data}` или `{ok: false, error: {kind, message_ru, retry}}`; код выхода 0 / 1, неверный вызов — 2.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import journal, schedule
from .config import LhError, data_dir, init_data
from . import projects as projects_mod
from .formats import Profile, load_profile, load_sources, set_field
from .state import HubState, build


def _day(value: Optional[str]) -> date:
    if not value:
        return date.today()
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise LhError("input", f"Дата — в виде ГГГГ-ММ-ДД, получено «{value}»")


def _course(state: HubState, cid: str):
    c = state.courses.get(cid)
    if c is None:
        known = ", ".join(sorted(state.courses)) or "курсов нет"
        raise LhError("data", f"Нет курса «{cid}» (есть: {known})")
    return c


def today(state: HubState, day: date, profile: Optional[Profile] = None) -> Dict[str, Any]:
    nd = schedule.next_day(state)
    # расширенный мини-тест — у первого урока после перерыва (R-4): первый курс дня, у которого мини-тест есть
    extended = schedule.first_lesson_after_break(state, day)
    extended_course = next((cid for cid in nd["courses"]
                            if not schedule.minitest(state, cid, day, False)["first_lesson"]), None) if extended else None
    last = schedule.last_study_day(state)
    courses = []
    for cid in nd["courses"]:
        c = state.courses[cid]
        topics = state.course_topics(cid)
        item: Dict[str, Any] = {
            "id": cid, "title": c.title, "role": c.role, "notebook_id": c.notebook_id or None,
            "minitest": schedule.minitest(state, cid, day, cid == extended_course),
            "weak": [{"id": w.topic, "title": state.topics[(cid, w.topic)].title, "status": w.status,
                      "since": w.opened.date().isoformat()} for w in state.active_weak(cid)],
            "next_topics": [{"id": t.id, "title": t.title, "intro": t.intro, "returned": t.back_to_lessons}
                            for t in topics if t.in_program and (t.state in ("program", "lessons") or t.back_to_lessons)][:2],
            "delayed_tests": schedule.delayed_tests(state, cid, day),
            "stuck": schedule.stuck(state, cid),
        }
        if nd["kind"] == "check":
            item["selfcheck_pool"] = schedule.selfcheck_pool(state, cid)
        courses.append(item)
    out = {"date": day.isoformat(), "queue_pos": nd["queue_pos"], "kind": nd["kind"], "kind_ru": nd["kind_ru"],
           "interrupted": nd["interrupted"], "continue": nd.get("continue", []), "extended_minitest": extended,
           "last_study_day": last.isoformat() if last else None, "courses": courses,
           "practice_projects": [{"title": p.title, "phrase": p.phrase} for p in (profile.projects if profile else [])
                                 if p.practice],
           "warnings": nd["warnings"] + state.warnings}
    return out


def status(state: HubState, cid: str, day: date) -> Dict[str, Any]:
    c = _course(state, cid)
    prog = state.programs.get(cid)
    topics = state.course_topics(cid)
    by_state: Dict[str, List[str]] = {}
    for t in topics:
        by_state.setdefault(t.state, []).append(t.id)
    in_prog = [t for t in topics if t.in_program]
    done = [t for t in in_prog if t.state in ("review", "consolidated", "cut") or t.passed_on]
    return {
        "course": {"id": c.id, "title": c.title, "role": c.role, "day": c.day, "status": c.status, "goal": c.goal,
                   "criteria": c.criteria, "notebook_id": c.notebook_id or None, "block": c.block},
        "program": {"version": prog.version, "base": prog.base, "checkpoints": prog.checkpoints} if prog else None,
        "sources": [vars(x) for x in load_sources(c.path.parent)] if c.path else [],
        "entry_level": state.entry_levels.get(cid),
        "progress": {"done": len(done), "total": len(in_prog)},
        "topics_by_state": by_state,
        "weak": [{"id": w.topic, "status": w.status, "source": w.source, "since": w.opened.date().isoformat()}
                 for w in state.active_weak(cid)],
        "stuck": schedule.stuck(state, cid),
        "delayed_tests_due": schedule.delayed_tests(state, cid, day),
        "delayed_scores": {t.id: t.delayed_score for t in topics if t.delayed_score is not None},
        "lessons": len(state.lessons.get(cid) or []),
    }


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lh", description="Расписание хаба Learning-hub")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    s = sub.add_parser("today", help="план учебного дня")
    s.add_argument("--date")
    s = sub.add_parser("minitest", help="темы мини-теста курса")
    s.add_argument("course")
    s.add_argument("--date")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--extended", action="store_true", default=None)
    g.add_argument("--normal", action="store_true")
    s = sub.add_parser("record", help="дописать событие в журнал своей машины")
    s.add_argument("type")
    s.add_argument("--course")
    s.add_argument("--topic")
    s.add_argument("--data", help="JSON-объект полей события")
    s.add_argument("--ts", help="время события ISO (по умолчанию — сейчас)")
    s = sub.add_parser("due", help="темы со сроком для колоды")
    s.add_argument("day", nargs="?")
    s.add_argument("--json", action="store_true", help="для совместимости: ответ всегда JSON")
    s = sub.add_parser("status", help="состояние курса")
    s.add_argument("course")
    s.add_argument("--date")
    s = sub.add_parser("set", help="правка поля в заголовке файла курса")
    s.add_argument("course")
    s.add_argument("field")
    s.add_argument("value")
    s = sub.add_parser("init", help="каркас папки данных")
    s.add_argument("--machine")
    s = sub.add_parser("project", help="итоговый проект блока")
    action = s.add_subparsers(dest="action", required=True)
    o = action.add_parser("open", help="завести проект: фраза, метки, ссылка и абзац до сдачи")
    o.add_argument("--course", required=True)
    o.add_argument("--phrase", required=True)
    o.add_argument("--tags", required=True, help="2 или 3 метки через запятую")
    o.add_argument("--link", required=True)
    o.add_argument("--paragraph", default="")
    o.add_argument("--paragraph-by", default="написано оператором")
    o.add_argument("--deadline", default="")
    pss = action.add_parser("pass", help="перевести в «сдан» и один раз записать файл события")
    pss.add_argument("--course", required=True)
    pss.add_argument("--number", required=True, type=int)
    return p


def run(a: argparse.Namespace) -> Any:
    c = a.command
    if c == "init":
        root = data_dir(required=False)
        if root is None:
            raise LhError("data", "Не задана папка данных хаба: переменная LH_DATA")
        return init_data(root, a.machine)
    root = data_dir()
    if c == "record":
        try:
            payload = json.loads(a.data) if a.data else {}
        except ValueError as e:
            raise LhError("input", f"--data — не JSON: {e}")
        if not isinstance(payload, dict):
            raise LhError("input", "--data — JSON-объект {…}")
        try:
            ts = journal.parse_ts(a.ts) if a.ts else None
        except ValueError:
            raise LhError("input", f"--ts — время ISO, например 2026-11-18T10:00:00+03:00; получено «{a.ts}»")
        return journal.append(root, a.type, a.course, a.topic, payload, ts).to_dict()
    if c == "project":
        if a.action == "open":
            tags = [part.strip() for part in a.tags.split(",") if part.strip()]
            return projects_mod.open_project(root, a.course, a.phrase, tags, a.link, a.paragraph,
                                             a.paragraph_by, a.deadline)
        return projects_mod.pass_project(root, a.course, a.number)
    if c == "set":
        state = build(root)
        course = _course(state, a.course)
        meta = set_field(course.path, a.field, a.value)  # type: ignore[arg-type]
        return {"course": a.course, "field": a.field, "value": a.value, "fields": list(meta)}
    state = build(root)
    if c == "today":
        return today(state, _day(a.date), load_profile(root))
    if c == "minitest":
        _course(state, a.course)
        extended = False if a.normal else (True if a.extended else None)
        return schedule.minitest(state, a.course, _day(a.date), extended)
    if c == "due":
        return schedule.due(state, _day(a.day))
    if c == "status":
        return status(state, a.course, _day(a.date))
    raise LhError("input", f"Неизвестная команда {c}")


def main(argv: Optional[List[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    a = _parser().parse_args(argv)
    try:
        response: Dict[str, Any] = {"ok": True, "data": run(a)}
    except LhError as e:
        response = e.to_response()
    except Exception as e:  # noqa: BLE001 — ответ всегда JSON (AS §7.2), без трассировки
        response = LhError("data", f"{type(e).__name__}: {e}").to_response()
    print(json.dumps(response, ensure_ascii=False, indent=1, default=str))
    return 0 if response["ok"] else 1
