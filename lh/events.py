"""Типы событий журнала и их обязательные поля (AS §6.2; D-35 — урок начат / закрыт).

Событие — `{ts, machine, type, course?, topic?, data}`. Здесь — что обязательно для каждого типа; лишние поля
в `data` допускаются (наращиваемое), неизвестный тип — отказ (ядро формата).
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from .config import LhError

#: тип → (нужен курс, нужна тема, обязательные поля data с их типами)
SPEC: Dict[str, Tuple[bool, bool, Dict[str, type]]] = {
    "course_created": (True, False, {}),
    "program_approved": (True, False, {"version": int}),
    "source_approved": (True, False, {}),
    "entry_test_done": (True, False, {"level": str, "added": list, "cut": list}),
    "day_started": (False, False, {"queue_pos": int, "kind": str}),
    "lesson_started": (True, False, {"topics": list}),      # D-35
    "lesson_step": (True, False, {"step": (int, str)}),     # type: ignore[dict-item]
    "minitest_answer": (True, True, {"correct": bool}),     # data.extended?, data.context: minitest|selfcheck
    "practice_error": (True, True, {}),
    "weak_opened": (True, True, {}),
    "weak_closed": (True, True, {}),
    "topic_passed": (True, True, {}),
    "lesson_closed": (True, False, {}),                     # D-35; data.topics?
    "delayed_test": (True, True, {"score": (int, float)}),  # type: ignore[dict-item]
    "conspect_queued": (True, True, {}),
    "conspect_sent": (True, True, {}),                      # data.note_id?
    "take_queued": (False, False, {"event": str}),          # D-64: постановка в очередь, без курса
    "take_sent": (False, False, {"event": str}),
    "deck_ordered": (True, False, {"date": str, "topics": list}),
    "deck_ready": (True, False, {"date": str, "topics": list}),
    "deck_failed": (True, False, {"date": str, "topics": list}),
    "replan_proposed": (True, False, {}),
    "replan_accepted": (True, False, {}),
    "replan_rejected": (True, False, {}),
    "block_closed": (True, False, {}),
    "final_project": (True, False, {"status": str}),
    "day_completed": (False, False, {}),
    "sync_done": (False, False, {}),
}

DAY_KINDS = ("A", "B", "check")


def validate(etype: str, course: Optional[str], topic: Optional[str], data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Проверить событие перед записью; вернуть нормализованный data."""
    if etype not in SPEC:
        raise LhError("input", f"Неизвестный тип события «{etype}». Известные: {', '.join(sorted(SPEC))}")
    need_course, need_topic, fields = SPEC[etype]
    if need_course and not course:
        raise LhError("input", f"Событию {etype} нужен курс (--course)")
    if need_topic and not topic:
        raise LhError("input", f"Событию {etype} нужна тема (--topic)")
    data = dict(data or {})
    for name, typ in fields.items():
        if name not in data:
            raise LhError("input", f"Событию {etype} нужно поле data.{name}")
        if typ is int and isinstance(data[name], bool) or not isinstance(data[name], typ):
            raise LhError("input", f"Событие {etype}: поле data.{name} — не того типа")
    if etype == "day_started" and data["kind"] not in DAY_KINDS:
        raise LhError("input", "day_started: data.kind — A, B или check")
    if etype == "delayed_test" and not 0 <= float(data["score"]) <= 100:
        raise LhError("input", "delayed_test: data.score — от 0 до 100")
    if etype in ("deck_ordered", "deck_ready", "deck_failed", "lesson_started", "entry_test_done"):
        for name in ("topics", "added", "cut"):
            if name in data and not all(isinstance(t, str) for t in data[name]):
                raise LhError("input", f"Событие {etype}: data.{name} — список строк")
    return data
