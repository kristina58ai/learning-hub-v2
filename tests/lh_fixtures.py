"""Заготовки для тестов расписания: временная папка данных, курсы, программы, события с заданным временем."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

from lh import journal
from lh.config import init_data
from lh.formats import render_front_matter

MSK = timezone(timedelta(hours=3))


def at(day: str, hour: int = 10, minute: int = 0) -> datetime:
    """Время события: «2026-11-18» → 2026-11-18 10:00 +03:00."""
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hour, minute, tzinfo=MSK)


class DataDir:
    """Временная папка данных с `.machine`; `use(...)` переключает машину, `ev(...)` пишет событие."""

    def __init__(self, machine: str = "laptop"):
        self.root = Path(tempfile.mkdtemp(prefix="lh-data-"))
        init_data(self.root, machine)
        self._old = os.environ.get("LH_DATA")
        os.environ["LH_DATA"] = str(self.root)

    def close(self) -> None:
        if self._old is None:
            os.environ.pop("LH_DATA", None)
        else:
            os.environ["LH_DATA"] = self._old
        shutil.rmtree(self.root, ignore_errors=True)

    def use(self, machine: str) -> None:
        (self.root / ".machine").write_text(machine + "\n", encoding="utf-8")

    def course(self, cid: str, role: str = "main", day: Optional[str] = "A", status: str = "идёт",
               title: Optional[str] = None, **extra: str) -> Path:
        d = self.root / "courses" / cid
        d.mkdir(parents=True, exist_ok=True)
        meta = {"id": cid, "title": title or cid, "role": role}
        if day:
            meta["day"] = day
        meta["status"] = status
        meta.update(extra)
        (d / "course.md").write_text(render_front_matter(meta, "Описание курса.\n"), encoding="utf-8")
        return d

    def program(self, cid: str, topics: Sequence[Tuple[str, str]], version: int = 1, status: str = "утверждена",
                marks: Optional[dict] = None) -> Path:
        """topics — [(id, название)], marks — {id: "(вводная)" | "(урезана)"}."""
        marks = marks or {}
        lines = ["## Блок 1. Основы", "### Неделя 1"]
        for tid, title in topics:
            lines.append(f"- [{tid}] {title}" + (f" {marks[tid]}" if tid in marks else ""))
        lines.append("- Контрольная точка: мини-проект")
        meta = {"version": str(version), "base": "реальный курс", "status": status}
        f = self.root / "courses" / cid / f"program_v{version}.md"
        f.write_text(render_front_matter(meta, "\n".join(lines) + "\n"), encoding="utf-8")
        return f

    def ev(self, etype: str, when: datetime, course: Optional[str] = None, topic: Optional[str] = None,
           **data) -> journal.Event:
        return journal.append(self.root, etype, course, topic, data, ts=when)

    def lesson(self, course: str, day: str, topics: Iterable[str], errors: Iterable[str] = (),
               passed: Iterable[str] = (), hour: int = 10) -> None:
        """Урок целиком: начат → ответы мини-теста (ошибки) → темы пройдены → закрыт."""
        topics = list(topics)
        self.ev("lesson_started", at(day, hour), course, topics=topics)
        for t in errors:
            self.ev("minitest_answer", at(day, hour, 5), course, t, correct=False)
        for t in passed:
            self.ev("topic_passed", at(day, hour, 40), course, t)
        self.ev("lesson_closed", at(day, hour, 50), course, topics=topics)

    def day(self, day: str, kind: str, pos: int, lessons=(), complete: bool = True) -> None:
        """Учебный день: начат → уроки (список kwargs для lesson) → завершён."""
        self.ev("day_started", at(day, 9), queue_pos=pos, kind=kind)
        for kw in lessons:
            self.lesson(day=day, **kw)
        if complete:
            self.ev("day_completed", at(day, 20))
