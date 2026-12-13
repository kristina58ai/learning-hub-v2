"""Запись календаря на срок проекта и отложенный тест (D-57, D-60, D-66).

Один пункт на курс, дату и вид. Повтор возвращает ту же запись и Горнило не зовёт.
`--project` не передаётся. Задачу в Google ставит чат после «да» оператора, не этот модуль.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from lh.formats import parse_front_matter, render_front_matter

from .config import data_dir
from .response import LayerError

KINDS = {"срок": "срок итогового проекта", "тест": "отложенный тест"}


def _folder(course: str) -> Path:
    root = data_dir(required=True)
    folder = root / "courses" / course
    if not (folder / "course.md").is_file():
        raise LayerError("library", f"Курса «{course}» нет", retry=False)
    store = folder / "calendar"
    store.mkdir(parents=True, exist_ok=True)
    return store


def _path(course: str, day: str, kind: str) -> Path:
    if kind not in KINDS:
        raise LayerError("library", "Вид дела — срок или тест", retry=False)
    if len(day) != 10 or day[4] != "-" or day[7] != "-":
        raise LayerError("library", "Дата — ГГГГ-ММ-ДД", retry=False)
    return _folder(course) / f"{day}-{kind}.md"


def load(course: str, day: str, kind: str) -> Optional[Dict[str, str]]:
    path = _path(course, day, kind)
    if not path.is_file():
        return None
    meta, _body = parse_front_matter(path.read_text(encoding="utf-8"))
    return {key: str(value) for key, value in meta.items() if isinstance(value, str)}


def save(course: str, day: str, kind: str, entry: Dict[str, str]) -> None:
    path = _path(course, day, kind)
    meta = {"course": course, "date": day, "kind": kind, "title": entry.get("title", ""),
            "key": entry.get("key", ""), "summary": entry.get("summary", ""), "link": entry.get("link", "")}
    path.write_text(render_front_matter(meta), encoding="utf-8", newline="\n")
