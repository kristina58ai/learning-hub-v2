"""Настройки и папка данных расписания (AS §4, §12.4; D-33, D-34).

- `LH_DATA` — папка репозитория состояния хаба (`learning-hub-data`).
- `.machine` в ней — имя машины для журнала, вне git; без него журнал не пишется (AS §12.4).
- Числа правил — здесь: размер мини-теста, перерыв, сроки, порог отложенного теста, цикл очереди.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Optional, Tuple

#: Цикл очереди учебных дней (R-1): А, Б, А, Б, А, Б, самопроверка.
QUEUE_CYCLE: Tuple[str, ...] = ("A", "B", "A", "B", "A", "B", "check")
MINITEST_SIZE = 5            # D-34
MINITEST_EXTENDED_SIZE = 10  # D-34
BREAK_DAYS = 3               # R-4, D-11
REVIEW_DAYS: Tuple[int, ...] = (7, 30)  # R-12: неделя, месяц
DELAYED_TEST_DAYS = 30       # R-12
CONSOLIDATED_SCORE = 80      # R-13
JOURNAL_FORMAT = 1           # AS §6.4

GITATTRIBUTES = "* text=auto eol=lf\n"
GITIGNORE = ".machine\n"


class LhError(Exception):
    """Ошибка расписания: kind — data (данные и файлы) или input (неверный вызов, событие), D-44."""

    def __init__(self, kind: str, message_ru: str):
        super().__init__(message_ru)
        self.kind = kind
        self.message_ru = message_ru

    def to_response(self) -> Dict[str, object]:
        return {"ok": False, "error": {"kind": self.kind, "message_ru": self.message_ru, "retry": False}}


def data_dir(required: bool = True) -> Optional[Path]:
    value = os.environ.get("LH_DATA")
    if not value:
        if required:
            raise LhError("data", "Не задана папка данных хаба: переменная LH_DATA")
        return None
    path = Path(value)
    if required and not path.is_dir():
        raise LhError("data", f"Папка данных хаба не найдена: {path}")
    return path


_MACHINE_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def machine_name(data: Path) -> Optional[str]:
    """Имя машины из `.machine`; нет файла или имя пустое — None (журнал писать нельзя)."""
    f = data / ".machine"
    if not f.is_file():
        return None
    name = f.read_text(encoding="utf-8").strip()
    return name or None


def init_data(data: Path, machine: Optional[str] = None) -> Dict[str, object]:
    """Каркас папки данных (D-36): `.gitattributes`, `.gitignore` (.machine), `profile.md` (пустой образец),
    папки курсов и журнала, `.machine` — если имя передано. Существующее не перезаписывается, кроме `.machine`
    по явному имени."""
    if machine is not None and not _MACHINE_RE.match(machine):
        raise LhError("input", "Имя машины — латиница, цифры, точка, дефис или подчёркивание (до 40 знаков)")
    data.mkdir(parents=True, exist_ok=True)
    created = []
    from .formats import PROFILE_TEMPLATE  # formats зависит от config — импорт здесь

    for rel, text in ((".gitattributes", GITATTRIBUTES), (".gitignore", GITIGNORE), ("profile.md", PROFILE_TEMPLATE)):
        p = data / rel
        if not p.exists():
            p.write_text(text, encoding="utf-8", newline="\n")
            created.append(rel)
    for rel in ("courses", "journal"):
        d = data / rel
        if not d.exists():
            d.mkdir()
            (d / ".gitkeep").write_text("", encoding="utf-8")
            created.append(rel + "/")
    if machine is not None:
        (data / ".machine").write_text(machine + "\n", encoding="utf-8", newline="\n")
        created.append(".machine")
    return {"path": str(data), "created": created, "machine": machine_name(data)}
