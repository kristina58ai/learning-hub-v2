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
контрольная точка — строка `- Контрольная точка: …`. Действует утверждённая с наибольшим version (имя файла
не важно); строка «- …» не по образцу темы и одинаковые version — предупреждения.

Источники курса `sources.md` и профиль `profile.md` (AS §6.1) — записи заголовками `## Название`, под ними
строки «ключ: значение»:

    ## Курс Эндрю Ына                      ## Предсказание цен (в profile.md, после заголовка с interests)
    type: видеокурс                        phrase: модель цен на квартиры по открытым данным
    approved_by: оператор                  practice: да
    date: 2026-11-18
    source_id: 5f1c…
    url: https://…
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
    """Поменять одно поле заголовка, остальное (порядок, комментарии, пустые строки, тело) — как было;
    запись атомарная."""
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
        raise LhError("input", f"Имя поля — латиница, цифры, подчёркивание: {key!r}")
    if "\n" in value or "\r" in value:
        raise LhError("input", "Значение поля — одной строкой")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    parse_front_matter(text)  # заголовок разбирается — иначе отказ до записи
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        lines = ["---", f"{key}: {value}", "---"] + lines
    else:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        at = next((i for i in range(1, end) if not lines[i][:1].isspace() and lines[i].partition(":")[0].strip() == key
                   and ":" in lines[i]), None)
        if at is None:
            lines.insert(end, f"{key}: {value}")
        else:
            stop = at + 1
            while stop < end and lines[stop].strip().startswith("- ") and lines[stop][:1].isspace():
                stop += 1  # бывший список под этим ключом
            lines[at:stop] = [f"{key}: {value}"]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    tmp.replace(path)
    return parse_front_matter("\n".join(lines))[0]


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
    warnings: List[str] = field(default_factory=list)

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
    warnings: List[str] = []
    block = week = ""
    seen = set()
    name = path.name if path else "программа"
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
                if line.startswith("- ") and not raw[:1].isspace():
                    warnings.append(f"{name}: строка «{line[:60]}» — не тема (нужно «- [id] Название») — пропущена")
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
                   checkpoints, path, warnings)


def load_program(course_dir: Path) -> Optional[Program]:
    """Действующая программа — утверждённая с наибольшим version (AS §6.1)."""
    best: Optional[Program] = None
    tie = ""
    for f in sorted(course_dir.glob("program_v*.md")):
        p = parse_program(f.read_text(encoding="utf-8"), f)
        if p.status != APPROVED:
            continue
        if best is not None and p.version == best.version:
            tie = f"{course_dir.name}: две утверждённые программы с version {p.version} ({best.path.name if best.path else ''}, " \
                  f"{f.name}) — действует первая"
        elif best is None or p.version > best.version:
            best, tie = p, ""
    if best is not None and tie:
        best.warnings.append(tie)
    return best


# --- источники и профиль -------------------------------------------------------------------------------------

def parse_entries(body: str) -> List[Tuple[str, Dict[str, str]]]:
    """Записи `## Название` и под ними строки «ключ: значение» (остальной текст — пропускается)."""
    out: List[Tuple[str, Dict[str, str]]] = []
    for raw in body.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("## "):
            out.append((line[3:].strip(), {}))
        elif out and ":" in line and not line.startswith(("-", "#", ">")):
            key, _, value = line.partition(":")
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key.strip()):
                out[-1][1][key.strip()] = value.strip()
    return out


@dataclass
class Source:
    title: str
    type: str = ""
    approved_by: str = ""
    date: str = ""
    source_id: str = ""
    url: str = ""


def load_sources(course_dir: Path) -> List[Source]:
    """Одобренные источники курса (`sources.md`, AS §6.1); файла нет — пусто."""
    f = course_dir / "sources.md"
    if not f.is_file():
        return []
    _, body = parse_front_matter(f.read_text(encoding="utf-8"))
    return [Source(title, kv.get("type", ""), kv.get("approved_by", ""), kv.get("date", ""), kv.get("source_id", ""),
                   kv.get("url", "")) for title, kv in parse_entries(body)]


YES = ("да", "yes", "true", "1")


@dataclass
class Project:
    title: str
    phrase: str = ""
    practice: bool = False   # разрешён для практики (белый список)


@dataclass
class Profile:
    interests: List[str] = field(default_factory=list)
    projects: List[Project] = field(default_factory=list)


PROFILE_TEMPLATE = ("---\ninterests:\n---\n"
                    "Проекты — заголовками «## Название», под каждым строки «phrase: одна фраза» и «practice: да|нет».\n")


def load_profile(data: Path) -> Optional[Profile]:
    """Профиль оператора (`profile.md`, AS §6.1): interests — списком в заголовке, проекты — записями."""
    f = data / "profile.md"
    if not f.is_file():
        return None
    meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
    interests = meta.get("interests", [])
    return Profile(interests if isinstance(interests, list) else [interests],
                   [Project(t, kv.get("phrase", ""), kv.get("practice", "").lower() in YES)
                    for t, kv in parse_entries(body)])
