"""Файлы состояния хаба (AS §6.1) — разбор и запись без сторонних библиотек (D-16).

Заголовок файла — между строками `---`, строки «ключ: значение»; список — ключ без значения и строки «  - элемент»:

    ---
    id: ML
    title: Машинное обучение
    role: main
    day: A
    status: идёт
    criteria:
      - решаю задачи курса без подсказок
    ---
    свободный текст

Программа `program_vN.md`: заголовок (version, base, status: черновик|утверждена), в теле — `## Блок …`,
`### Неделя …`, темы строками `- [id] Название`, с пометками `(вводная)` и `(урезана)` в конце;
контрольная точка — строка `- Контрольная точка: …`. Действует последняя утверждённая версия.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .config import LhError

Value = Union[str, List[str]]

ROLES = {"main": "main", "главный": "main", "support": "support", "поддерживающий": "support"}
DAYS = {"A": "A", "А": "A", "B": "B", "Б": "B"}  # латиница и кириллица
STATUSES = ("черновик", "входной тест", "идёт", "пауза", "завершён")
APPROVED = "утверждена"


# --- заголовок ---------------------------------------------------------------------------------------------

def parse_front_matter(text: str) -> Tuple[Dict[str, Value], str]:
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: Dict[str, Value] = {}
    current: Optional[str] = None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:])
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and current is not None:
            lst = meta.setdefault(current, [])
            if isinstance(lst, list):
                lst.append(stripped[2:].strip())
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise LhError("data", f"Строка заголовка без «:»: {line.strip()!r}")
        key, value = key.strip(), value.strip()
        current = key
        meta[key] = value if value else []
    raise LhError("data", "Заголовок файла не закрыт строкой ---")


def render_front_matter(meta: Dict[str, Value], body: str = "") -> str:
    out = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            out.append(f"{k}:")
            out.extend(f"  - {item}" for item in v)
        else:
            out.append(f"{k}: {v}")
    out.append("---")
    text = "\n".join(out) + "\n"
    if body:
        text += body if body.startswith("\n") else body
    return text


def set_field(path: Path, key: str, value: str) -> Dict[str, Value]:
    """Поменять одно поле заголовка, остальное (порядок, тело) — как было; запись атомарная."""
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
        raise LhError("input", f"Имя поля — латиница, цифры, подчёркивание: {key!r}")
    if "\n" in value:
        raise LhError("input", "Значение поля — одной строкой")
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    meta[key] = value
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(render_front_matter(meta, body), encoding="utf-8", newline="\n")
    tmp.replace(path)
    return meta


# --- курс --------------------------------------------------------------------------------------------------

@dataclass
class Course:
    id: str
    title: str
    role: str            # main | support
    day: Optional[str]   # A | B | None
    status: str
    goal: str = ""
    criteria: List[str] = field(default_factory=list)
    notebook_id: str = ""
    block: str = ""
    path: Optional[Path] = None


def _scalar(meta: Dict[str, Value], key: str, default: str = "") -> str:
    v = meta.get(key, default)
    return v if isinstance(v, str) else default


def load_course(course_dir: Path) -> Course:
    f = course_dir / "course.md"
    if not f.is_file():
        raise LhError("data", f"Нет файла курса: {f}")
    meta, _ = parse_front_matter(f.read_text(encoding="utf-8"))
    cid = _scalar(meta, "id") or course_dir.name
    role_raw = _scalar(meta, "role", "support").lower()
    role = ROLES.get(role_raw)
    if role is None:
        raise LhError("data", f"Курс {cid}: роль «{role_raw}» — нужна main (главный) или support (поддерживающий)")
    day_raw = _scalar(meta, "day").upper()
    day = DAYS.get(day_raw) if day_raw else None
    if day_raw and day is None:
        raise LhError("data", f"Курс {cid}: день «{day_raw}» — нужен A или B")
    status = _scalar(meta, "status", "черновик").lower()
    if status not in STATUSES:
        raise LhError("data", f"Курс {cid}: статус «{status}» — один из: {', '.join(STATUSES)}")
    crit = meta.get("criteria", [])
    return Course(cid, _scalar(meta, "title") or cid, role, day, status, _scalar(meta, "goal"),
                  crit if isinstance(crit, list) else [crit], _scalar(meta, "notebook_id"), _scalar(meta, "block"), f)


def load_courses(data: Path) -> Dict[str, Course]:
    root = data / "courses"
    out: Dict[str, Course] = {}
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if (d / "course.md").is_file():
            c = load_course(d)
            out[c.id] = c
    return out


# --- программа ---------------------------------------------------------------------------------------------

@dataclass
class Topic:
    id: str
    title: str
    block: str = ""
    week: str = ""
    intro: bool = False
    cut: bool = False
    order: int = 0


@dataclass
class Program:
    version: int
    status: str
    base: str
    topics: List[Topic]
    checkpoints: List[str]
    path: Optional[Path] = None

    def topic(self, tid: str) -> Optional[Topic]:
        return next((t for t in self.topics if t.id == tid), None)


_TOPIC_RE = re.compile(r"^-\s*\[([^\]]+)\]\s*(.+?)\s*$")
_MARKS = (("(вводная)", "intro"), ("(урезана)", "cut"))


def parse_program(text: str, path: Optional[Path] = None) -> Program:
    meta, body = parse_front_matter(text)
    try:
        version = int(_scalar(meta, "version", "0") or 0)
    except ValueError:
        raise LhError("data", f"Программа {path}: version — число")
    topics: List[Topic] = []
    checkpoints: List[str] = []
    block = week = ""
    seen = set()
    for raw in body.split("\n"):
        line = raw.strip()
        if line.startswith("## "):
            block, week = line[3:].strip(), ""
        elif line.startswith("### "):
            week = line[4:].strip()
        elif line.lower().startswith("- контрольная точка"):
            checkpoints.append(line[2:].strip())
        else:
            m = _TOPIC_RE.match(line)
            if not m:
                continue
            tid, title = m.group(1).strip(), m.group(2)
            flags = {"intro": False, "cut": False}
            changed = True
            while changed:
                changed = False
                for mark, name in _MARKS:
                    if title.lower().endswith(mark):
                        title, flags[name], changed = title[: -len(mark)].rstrip(), True, True
            if tid in seen:
                raise LhError("data", f"Программа {path}: тема [{tid}] повторяется")
            seen.add(tid)
            topics.append(Topic(tid, title, block, week, flags["intro"], flags["cut"], len(topics)))
    return Program(version, _scalar(meta, "status", "черновик").lower(), _scalar(meta, "base"), topics,
                   checkpoints, path)


def load_program(course_dir: Path) -> Optional[Program]:
    """Действующая программа — последняя версия со статусом «утверждена» (AS §6.1)."""
    best: Optional[Program] = None
    for f in course_dir.glob("program_v*.md"):
        p = parse_program(f.read_text(encoding="utf-8"), f)
        if p.status == APPROVED and (best is None or p.version > best.version):
            best = p
    return best
