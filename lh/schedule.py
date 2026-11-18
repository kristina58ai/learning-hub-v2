"""Расчёты расписания по проекции (AS §7.4; FS R-1–R-7, R-12–R-14; D-11, D-33, D-34, D-41).

- очередь: место — число завершённых дней; цикл А,Б,А,Б,А,Б,самопроверка; пропуск дня очередь не двигает;
- курсы дня — по полю day (D-33) и статусу «идёт»; самопроверка — все идущие курсы;
- прерванный день — продолжение с урока и шага;
- перерыв ≥3 дней → первый урок после него — с расширенным мини-тестом (R-4); мини-тест 5/10 тем (D-34);
- темы для колоды: срок наступил и в колоду после него не попадали (D-41); колода той же даты тему не прячет —
  повторный вызов за дату (задание 21:00) получает тот же список, дубля нет — слой проверяет колоду по имени (D-23);
- день самопроверки: кроме мини-теста — пул тем по всем курсам (на повторении, урезанные, закреплённые).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from .config import BREAK_DAYS, MINITEST_EXTENDED_SIZE, MINITEST_SIZE, QUEUE_CYCLE
from .formats import Course
from .state import HubState, Lesson, TopicState

KIND_RU = {"A": "день А", "B": "день Б", "check": "самопроверка"}


# --- очередь (T3) --------------------------------------------------------------------------------------------

def queue_kind(pos: int) -> str:
    return QUEUE_CYCLE[pos % len(QUEUE_CYCLE)]


def running(state: HubState) -> List[Course]:
    return [c for c in state.courses.values() if c.status == "идёт"]


def day_courses(state: HubState, kind: str) -> Tuple[List[Course], List[str]]:
    """Курсы дня и предупреждения (два главных, курс без дня)."""
    warnings: List[str] = []
    run = running(state)
    for c in run:
        if c.day is None:
            warnings.append(f"У курса {c.id} не задан день (day: A или B) — в дни А/Б он не попадёт")
    if kind == "check":
        chosen = run
    else:
        chosen = [c for c in run if c.day == kind]
        mains = [c.id for c in chosen if c.role == "main"]
        if len(mains) > 1:
            warnings.append(f"В {KIND_RU[kind]} два главных курса ({', '.join(mains)}) — по правилу главный один")
        if not mains and chosen:
            warnings.append(f"В {KIND_RU[kind]} нет главного курса")
    chosen = sorted(chosen, key=lambda c: (c.role != "main", c.id))
    return chosen, warnings


def next_day(state: HubState) -> Dict[str, Any]:
    """Какой учебный день следующий (или какой продолжается)."""
    open_day = state.open_day()
    done = len(state.completed_days())
    if open_day is not None:
        kind, pos = open_day.kind, open_day.queue_pos
    else:
        pos = done
        kind = queue_kind(pos)
    courses, warnings = day_courses(state, kind)
    out: Dict[str, Any] = {"queue_pos": pos, "kind": kind, "kind_ru": KIND_RU[kind],
                           "courses": [c.id for c in courses], "interrupted": open_day is not None,
                           "warnings": warnings}
    if open_day is not None:
        out["continue"] = continue_from(state, [c.id for c in courses])
    return out


def continue_from(state: HubState, course_ids: List[str]) -> List[Dict[str, Any]]:
    """Прерванный день: незакрытые уроки — с какого шага продолжать (FS §4.3 «при сбое»)."""
    out = []
    for cid in course_ids:
        lesson = state.open_lesson(cid)
        if lesson is not None:
            out.append({"course": cid, "lesson_no": lesson.no, "topics": lesson.topics, "last_step": lesson.last_step})
    return out


# --- перерыв (T5) --------------------------------------------------------------------------------------------

def last_study_day(state: HubState) -> Optional[date]:
    done = state.completed_days()
    return done[-1].completed.date() if done else None  # type: ignore[union-attr]


def is_break(state: HubState, today: date) -> bool:
    """Перерыв ≥3 календарных дней после последнего учебного дня (R-4, D-11)."""
    last = last_study_day(state)
    return last is not None and (today - last).days >= BREAK_DAYS


def first_lesson_after_break(state: HubState, today: date, current: Optional[Lesson] = None) -> bool:
    """Перерыв был и после последнего завершённого дня ещё ни один урок не начат (R-4: «первый урок»).
    `current` — урок, начатый до вызова мини-теста, — не считается."""
    if not is_break(state, today):
        return False
    since = state.completed_days()[-1].completed
    return not any(ls.started > since for lessons in state.lessons.values() for ls in lessons  # type: ignore[operator]
                   if ls is not current)


# --- «застрял» (T5) ------------------------------------------------------------------------------------------

def stuck(state: HubState, course: str) -> List[str]:
    """Темы, по которым ошибки в двух последних закрытых уроках курса подряд (R-7)."""
    closed = [ls for ls in state.lessons.get(course) or [] if ls.closed]
    if len(closed) < 2:
        return []
    a, b = closed[-2], closed[-1]
    return [t for t in b.errors if t in a.errors]


# --- сроки (T4) ----------------------------------------------------------------------------------------------

def due_reviews(t: TopicState, day: date) -> List[date]:
    """Наступившие сроки повторения темы, ещё не покрытые колодой после наступления (D-41).
    Колода покрывает срок, если её дата ≥ срока и раньше спрошенной даты; сорвавшиеся сняты в проекции."""
    if t.state == "consolidated":
        return []
    return [r for r in t.reviews if r <= day and not any(r <= dd < day for dd in t.deck_dates)]


def delayed_tests(state: HubState, course: str, day: date) -> List[str]:
    """Отложенные тесты, срок которых наступил и которые ещё не сданы (R-12, R-13)."""
    return [t.id for t in state.course_topics(course) if t.delayed_due is not None and t.delayed_due <= day]


# --- отбор тем (T6) ------------------------------------------------------------------------------------------

def due(state: HubState, day: date) -> List[Dict[str, Any]]:
    """Темы для колоды на дату по курсам (D-29 формат, D-41 правило); курсы без тем — с пустым списком."""
    out = []
    for c in sorted(running(state), key=lambda c: c.id):
        topics = [t for t in state.course_topics(c.id) if due_reviews(t, day)]
        out.append({"course": c.id, "topics": [t.title for t in topics], "topic_ids": [t.id for t in topics]})
    return out


def minitest(state: HubState, course: str, day: date, extended: Optional[bool] = None) -> Dict[str, Any]:
    """Темы мини-теста (R-3, D-34): сначала слабые места, потом темы со сроком; 5 или 10 (первый урок после
    перерыва). Урок курса, начатый до вызова, не считается — порядок «урок начат» / мини-тест не важен."""
    current = state.open_lesson(course)
    prior = [ls for ls in state.lessons.get(course) or [] if ls is not current]
    if extended is None:
        extended = first_lesson_after_break(state, day, current)
    limit = MINITEST_EXTENDED_SIZE if extended else MINITEST_SIZE
    if not prior:
        return {"course": course, "extended": extended, "limit": limit, "topics": [], "first_lesson": True,
                "note": "Первый урок курса — мини-теста нет (R-3)"}
    picked: List[Dict[str, Any]] = []
    seen = set()
    for w in state.active_weak(course):
        t = state.topics[(course, w.topic)]
        picked.append({"id": t.id, "title": t.title, "why": "weak", "since": w.opened.date().isoformat()})
        seen.add(t.id)
    overdue = []
    for t in state.course_topics(course):
        if t.id in seen or t.state == "consolidated":
            continue
        reached = [r for r in t.reviews if r <= day]
        if not reached:
            continue
        last_due = max(reached)
        if any(d >= last_due for d in t.tested_on):
            continue  # после наступившего срока уже проверялась
        overdue.append((min(r for r in reached if not any(d >= r for d in t.tested_on)), t))
    overdue.sort(key=lambda x: (x[0], x[1].order))
    for since, t in overdue:
        picked.append({"id": t.id, "title": t.title, "why": "due", "since": since.isoformat()})
    return {"course": course, "extended": extended, "limit": limit, "topics": picked[:limit], "first_lesson": False,
            "more": max(0, len(picked) - limit)}


def selfcheck_pool(state: HubState, course: str) -> List[Dict[str, Any]]:
    """День самопроверки: темы курса, уже ушедшие из уроков — на повторении, урезанные, закреплённые
    (решение плана (3): закреплённая остаётся в самопроверке); давно не проверенные — первыми.
    Слабые места сюда не входят — они в мини-тесте."""
    out = []
    for t in state.course_topics(course):
        if t.weak and t.weak.active or t.state not in ("review", "cut", "consolidated"):
            continue
        checked = max(t.tested_on + [x for x in (t.passed_on, t.delayed_on) if x], default=None)
        out.append((checked or date.min, t.order, {"id": t.id, "title": t.title, "state": t.state,
                                                   "last_checked": checked.isoformat() if checked else None}))
    out.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in out]
