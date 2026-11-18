"""Проекция (AS §6.3): файлы курсов и программ + журналы всех машин по времени → состояние хаба.

Производное, в git не лежит — пересчитывается при каждом запуске. Правила — Functional_Specification §2–§3:
- тема: в программе → в уроках → пройдена (сроки +7 и +30 дней, отложенный тест +30, R-12) → на повторении →
  закреплена (отложенный ≥80 %, R-13); ошибка где угодно → слабое место (R-5); слабое место закрыто — тема
  снова пройдена: новые сроки от даты закрытия (D-42); урезанная по входному тесту сразу получает сроки (R-15),
  ошибка по ней возвращает её в уроки;
- слабое место: открыто → в работе (начался следующий урок курса) → закрыто мини-тестом без ошибки в
  следующем уроке (R-6); снова ошибка — опять «открыто»; самопроверка открывает, но не закрывает;
  отметка роли weak_opened открывает, weak_closed не закрывает (R-21);
- урок: «урок начат» … «урок закрыт» (D-35), ошибки урока — для «застрял» (R-7);
- учебный день: «день начат» … «день завершён»; повторный «день начат» без завершения — продолжение (FS §2);
  место и тип дня — по очереди (число завершённых дней), не по данным события (R-21);
- колода: тему покрывает колода её даты или позже; сорвавшаяся (deck_failed за ту дату) — не покрывает (R-14, D-41).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import journal
from .config import CONSOLIDATED_SCORE, DELAYED_TEST_DAYS, QUEUE_CYCLE, REVIEW_DAYS
from .formats import Course, Program, load_courses, load_program

Key = Tuple[str, str]  # (курс, тема)


@dataclass
class WeakSpot:
    course: str
    topic: str
    opened: datetime
    source: str                # minitest | selfcheck | practice | delayed | manual
    lesson_no: int             # номер урока курса последней ошибки (вне урока — последнего начатого)
    status: str = "open"       # open | in_work | closed
    closed: Optional[datetime] = None
    last_error: Optional[datetime] = None

    @property
    def active(self) -> bool:
        return self.status in ("open", "in_work")


@dataclass
class TopicState:
    course: str
    id: str
    title: str
    order: int = 10_000
    in_program: bool = True
    intro: bool = False
    state: str = "program"     # program | cut | lessons | review | consolidated | weak
    passed_on: Optional[date] = None
    reviews: List[date] = field(default_factory=list)
    delayed_due: Optional[date] = None
    delayed_score: Optional[float] = None
    delayed_on: Optional[date] = None
    tested_on: List[date] = field(default_factory=list)
    deck_dates: List[date] = field(default_factory=list)
    errors: List[date] = field(default_factory=list)
    weak: Optional[WeakSpot] = None
    known: bool = False            # была в цикле повторений (получала сроки)
    back_to_lessons: bool = False  # урезанная с ошибкой — ждёт урока (R-15)

    def schedule_from(self, start: date) -> None:
        self.reviews = [start + timedelta(days=n) for n in REVIEW_DAYS]
        self.delayed_due = start + timedelta(days=DELAYED_TEST_DAYS)
        self.known = True


@dataclass
class Lesson:
    course: str
    no: int
    started: datetime
    topics: List[str]
    closed: Optional[datetime] = None
    errors: List[str] = field(default_factory=list)
    last_step: Optional[object] = None


@dataclass
class Day:
    started: datetime
    kind: str
    queue_pos: int
    completed: Optional[datetime] = None
    resumed: int = 0


@dataclass
class HubState:
    courses: Dict[str, Course]
    programs: Dict[str, Optional[Program]]
    topics: Dict[Key, TopicState] = field(default_factory=dict)
    weak_history: List[WeakSpot] = field(default_factory=list)
    lessons: Dict[str, List[Lesson]] = field(default_factory=dict)
    days: List[Day] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    entry_levels: Dict[str, str] = field(default_factory=dict)

    # --- выборки ---
    def course_topics(self, course: str) -> List[TopicState]:
        return sorted((t for (c, _), t in self.topics.items() if c == course), key=lambda t: (t.order, t.id))

    def active_weak(self, course: Optional[str] = None) -> List[WeakSpot]:
        out = [t.weak for t in self.topics.values() if t.weak and t.weak.active and (course is None or t.course == course)]
        return sorted(out, key=lambda w: w.opened)

    def completed_days(self) -> List[Day]:
        return [d for d in self.days if d.completed]

    def open_day(self) -> Optional[Day]:
        return self.days[-1] if self.days and not self.days[-1].completed else None

    def open_lesson(self, course: str) -> Optional[Lesson]:
        ls = self.lessons.get(course) or []
        return ls[-1] if ls and not ls[-1].closed else None


class _Builder:
    def __init__(self, state: HubState):
        self.s = state
        self.approved: Dict[Tuple[str, int], date] = {}

    def topic(self, course: str, ident: str) -> TopicState:
        key = (course, ident)
        t = self.s.topics.get(key)
        if t is None:
            # по названию (колода, ответы роли) — то же, что по id
            t = next((x for (c, _), x in self.s.topics.items() if c == course and x.title == ident), None)
        if t is None:
            t = TopicState(course, ident, ident, in_program=False)
            self.s.topics[key] = t
        return t

    def lesson_no(self, course: str) -> int:
        return len(self.s.lessons.get(course) or [])

    def open_weak(self, t: TopicState, when: datetime, source: str) -> None:
        w = t.weak
        if w and w.active:
            # снова ошибка: «в работе» → «открыто» (FS §2); «следующий» урок считается от этой ошибки
            w.status, w.lesson_no, w.last_error = "open", self.lesson_no(t.course), when
            t.state = "weak"
            return
        if t.state == "cut":
            # ошибка по урезанной — тема снова в уроки (R-15); сроки — когда пройдёт
            t.back_to_lessons = True
            t.reviews, t.delayed_due = [], None
        w = WeakSpot(t.course, t.id, when, source, self.lesson_no(t.course), last_error=when)
        t.weak = w
        t.state = "weak"
        self.s.weak_history.append(w)

    def close_weak(self, t: TopicState, when: datetime) -> None:
        if not (t.weak and t.weak.active):
            return
        t.weak.status, t.weak.closed = "closed", when
        if t.back_to_lessons:
            # ждёт урока (R-15): «в уроках», если её уже снова проходили, иначе — в очереди программы
            t.state = "lessons" if self.was_taught(t, since=t.weak.opened) else "program"
        elif t.known:
            # слабое место → в уроках → пройдена → на повторении (FS §2): новые сроки от закрытия
            t.schedule_from(when.date())
            t.state = "review"
        else:
            t.state = "lessons" if self.was_taught(t) else "program"

    def after_error(self, w: WeakSpot, ev: journal.Event) -> bool:
        """«Следующий» мини-тест (R-6): урок курса позже урока ошибки; без событий урока — другой день."""
        lesson = self.s.open_lesson(ev.course)
        if lesson is not None:
            return lesson.no > w.lesson_no
        last = w.last_error or w.opened
        return ev.ts.date() > last.date()

    def deck(self, course: str, typ: str, day: date, topics: List[str]) -> None:
        if typ == "deck_failed":
            # колода за дату не собралась — темы остаются к колоде (R-14 «не собралась — вчерашняя»)
            for (c, _), t in self.s.topics.items():
                if c == course:
                    t.deck_dates = [x for x in t.deck_dates if x != day]
            return
        for ident in topics:
            t = self.topic(course, ident)
            if day not in t.deck_dates:
                t.deck_dates.append(day)

    def was_taught(self, t: TopicState, since: Optional[datetime] = None) -> bool:
        return any(t.id in ls.topics and (since is None or ls.started >= since)
                   for ls in self.s.lessons.get(t.course) or [])

    def error(self, ev: journal.Event, source: str) -> None:
        t = self.topic(ev.course, ev.topic)
        d = ev.ts.date()
        t.errors.append(d)
        lesson = self.s.open_lesson(ev.course)
        if lesson is not None and t.id not in lesson.errors:
            lesson.errors.append(t.id)
        self.open_weak(t, ev.ts, source)

    def apply(self, ev: journal.Event) -> None:
        s, typ, data = self.s, ev.type, ev.data
        d = ev.ts.date()
        if typ == "program_approved":
            version = int(data["version"])
            self.approved[(ev.course, version)] = d
            prog = s.programs.get(ev.course)
            if prog is not None and prog.version == version:
                # урезанные пометкой в программе — сроки от даты утверждения (R-15)
                for p_topic in prog.topics:
                    t = s.topics[(ev.course, p_topic.id)]
                    if p_topic.cut and t.state == "cut" and not t.known:
                        t.schedule_from(d)
        elif typ == "entry_test_done":
            s.entry_levels[ev.course] = str(data.get("level", ""))
            for tid in data.get("cut", []):
                t = self.topic(ev.course, tid)
                if t.state in ("program", "cut"):
                    t.state = "cut"
                    t.schedule_from(d)
        elif typ == "day_started":
            got = (data.get("kind"), data.get("queue_pos"))
            open_day = s.open_day()
            if open_day is not None:
                open_day.resumed += 1  # прерванный день продолжается (FS §2)
                if got != (open_day.kind, open_day.queue_pos):
                    s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: «день начат» ({got[0]}, место {got[1]}) при открытом "
                                      f"дне {open_day.kind}, место {open_day.queue_pos} — продолжается открытый день")
            else:
                pos = len(s.completed_days())
                kind = QUEUE_CYCLE[pos % len(QUEUE_CYCLE)]
                if got != (kind, pos):
                    s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: «день начат» ({got[0]}, место {got[1]}), по очереди — "
                                      f"{kind}, место {pos}; взято по очереди (R-21)")
                s.days.append(Day(ev.ts, kind, pos))
        elif typ == "day_completed":
            open_day = s.open_day()
            if open_day is None:
                s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: «день завершён» без начатого дня — пропущено")
            else:
                open_day.completed = ev.ts
        elif typ == "lesson_started":
            prev = s.open_lesson(ev.course)
            if prev is not None:
                prev.closed = prev.closed or ev.ts
                s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: курс {ev.course} — новый урок без «урок закрыт»; прошлый закрыт")
            lesson = Lesson(ev.course, self.lesson_no(ev.course) + 1, ev.ts, list(data.get("topics", [])))
            s.lessons.setdefault(ev.course, []).append(lesson)
            for w in s.active_weak(ev.course):
                if w.status == "open" and lesson.no > w.lesson_no:
                    w.status = "in_work"
            for tid in lesson.topics:
                t = self.topic(ev.course, tid)
                if t.state in ("program", "cut"):
                    t.state = "lessons"
        elif typ == "lesson_step":
            lesson = s.open_lesson(ev.course)
            if lesson is not None:
                lesson.last_step = data.get("step")
        elif typ == "lesson_closed":
            lesson = s.open_lesson(ev.course)
            if lesson is not None:
                lesson.closed = ev.ts
        elif typ == "minitest_answer":
            t = self.topic(ev.course, ev.topic)
            t.tested_on.append(d)
            selfcheck = data.get("context") == "selfcheck"
            if not data.get("correct"):
                self.error(ev, "selfcheck" if selfcheck else "minitest")
            elif t.weak and t.weak.active and not selfcheck and self.after_error(t.weak, ev):
                self.close_weak(t, ev.ts)  # следующий мини-тест без ошибки (R-6)
        elif typ == "practice_error":
            self.error(ev, "practice")
        elif typ == "weak_opened":
            t = self.topic(ev.course, ev.topic)
            if not (t.weak and t.weak.active):
                self.open_weak(t, ev.ts, "manual")
        elif typ == "weak_closed":
            t = self.topic(ev.course, ev.topic)
            if t.weak and t.weak.active:
                s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: weak_closed по {ev.course}/{t.id} — слабое место закрывает "
                                  "только мини-тест без ошибки в следующем уроке (R-6); пропущено")
        elif typ == "topic_passed":
            t = self.topic(ev.course, ev.topic)
            t.passed_on = d
            t.schedule_from(d)
            t.back_to_lessons = False
            if not (t.weak and t.weak.active):
                t.state = "review"
        elif typ == "delayed_test":
            t = self.topic(ev.course, ev.topic)
            t.delayed_score = float(data["score"])
            t.delayed_due, t.delayed_on = None, d
            if t.delayed_score >= CONSOLIDATED_SCORE:
                if not (t.weak and t.weak.active):
                    t.state = "consolidated"
                    t.reviews = []
            else:
                t.errors.append(d)
                self.open_weak(t, ev.ts, "delayed")
        elif typ in ("deck_ordered", "deck_ready", "deck_failed"):
            try:
                deck_day = date.fromisoformat(str(data.get("date")))
            except ValueError:
                s.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: {typ} с неверной датой — пропущено")
                return
            self.deck(ev.course, typ, deck_day, [str(x) for x in data.get("topics", [])])

    def finish(self) -> None:
        """Конец прохода журнала — пока ничего не досчитывается (место для будущих правил)."""


def build(data_root: Path) -> HubState:
    courses = load_courses(data_root)
    programs = {cid: load_program(c.path.parent) for cid, c in courses.items()}  # type: ignore[union-attr]
    state = HubState(courses, programs)
    for cid, prog in programs.items():
        if prog is None:
            continue
        for p in prog.topics:
            # урезанная пометкой в программе — сразу «урезана»; сроки — с событием утверждения программы
            state.topics[(cid, p.id)] = TopicState(cid, p.id, p.title, p.order, True, p.intro,
                                                   state="cut" if p.cut else "program")
    events, warnings = journal.read_all(data_root)
    state.warnings.extend(warnings)
    for cid, c in courses.items():
        prog = programs.get(cid)
        if prog is None and c.status in ("идёт", "входной тест"):
            state.warnings.append(f"У курса {cid} нет утверждённой программы (program_vN.md со status: утверждена)")
        elif prog is not None:
            state.warnings.extend(prog.warnings)
    b = _Builder(state)
    for ev in events:
        if ev.course and ev.course not in courses and ev.type not in ("course_created",):
            state.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: событие {ev.type} для неизвестного курса {ev.course}")
        try:
            b.apply(ev)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            state.warnings.append(f"{ev.ts:%Y-%m-%d %H:%M}: событие {ev.type} не применено ({type(e).__name__}: {e})")
    b.finish()
    return state
