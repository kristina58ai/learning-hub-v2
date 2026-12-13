"""Итоговый проект и файл события «изучено» (D-56, D-65).

Запись — `courses/<курс>/projects/<номер>.md`. Рядом `<номер>.event.md` — файл Горнила:
пишется один раз при «сдан» и больше не меняется. Фразу, метки, ссылку и абзац заполняют
до сдачи. Нет полей — «сдан» не ставится.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import LhError, machine_name
from .formats import parse_front_matter, render_front_matter
from . import journal

PARAGRAPH_BY = ("сгенерировано", "написано оператором", "нет")
STATUSES = ("назначен", "сдан", "объявлен")
HOSTS = {"desktop-f0kal6i": "laptop", "desktop-sesojbv": "pc"}
_NUMLIKE = re.compile(r"^-?\d+(\.\d+)?$")
_WORDS = {"null", "~", "true", "false"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def feed_machine(data: Path) -> str:
    """`pc` или `laptop` для шапки Горнила. Имена двух машин оператора — из спецификации."""
    raw = (machine_name(data) or "").strip().lower()
    if raw in ("pc", "laptop"):
        return raw
    mapped = HOSTS.get(raw)
    if mapped:
        return mapped
    raise LhError("data", "В .machine нужно pc, laptop или имя ноутбука либо ПК из установки")


def _needs_quotes(text: str, in_list: bool = False) -> bool:
    if not text or text != text.strip() or text.lower() in _WORDS or _NUMLIKE.match(text):
        return True
    if text[0] in "\"'[]{}#&*!|>%@`," or ": " in text or " #" in text or text.endswith(":"):
        return True
    return in_list and any(ch in text for ch in ",[]")


def _scalar(value: Any, in_list: bool = False) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_scalar(item, True) for item in value) + "]"
    text = str(value)
    if "\n" in text or "\r" in text:
        raise LhError("input", "В шапке события не бывает перевода строки")
    if _needs_quotes(text, in_list):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


_CANON = ("format", "time", "hub", "project", "type", "level", "tags", "link",
          "paragraph_by", "fixes", "hide", "machine")
_FILE = ("format", "id", "time", "hub", "project", "type", "level", "tags", "link",
         "paragraph_by", "fixes", "hide", "machine")


def _lines(header: Dict[str, Any], keys: tuple) -> str:
    return "\n".join(f"{key}: {_scalar(header[key])}" for key in keys)


def event_text(header: Dict[str, Any], phrase: str, paragraph: str) -> tuple:
    """Текст файла и его id. Id считается от шапки без поля id, как в Горниле."""
    canon = _lines(header, _CANON)
    stamp = datetime.fromisoformat(header["time"]).strftime("%Y-%m-%dT%H-%M-%S")
    digest = hashlib.sha1(canon.encode("utf-8")).hexdigest()[:4]
    event_id = f"{stamp}_{header['machine']}_{digest}"
    full = dict(header)
    full["id"] = event_id
    if paragraph:
        body = phrase.rstrip() + "\n\n" + paragraph.rstrip() + "\n"
    else:
        body = phrase.rstrip() + "\n"
    return event_id, "---\n" + _lines(full, _FILE) + "\n---\n" + body


def _dir(data: Path, course: str) -> Path:
    folder = data / "courses" / course
    if not (folder / "course.md").is_file():
        raise LhError("input", f"Курса «{course}» нет")
    projects = folder / "projects"
    projects.mkdir(parents=True, exist_ok=True)
    return projects


def _path(data: Path, course: str, number: int) -> Path:
    return _dir(data, course) / f"{number}.md"


def _event_path(record: Path) -> Path:
    return record.with_name(record.stem + ".event.md")


def _read(path: Path) -> Dict[str, Any]:
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    meta["number"] = int(path.stem)
    meta["_body"] = body
    meta["_path"] = path
    return meta


def _as_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str) and value:
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


def _check_fields(phrase: str, tags: List[str], link: str, paragraph: str, paragraph_by: str,
                  deadline: str = "") -> None:
    if paragraph_by not in PARAGRAPH_BY:
        raise LhError("input", "paragraph_by — сгенерировано, написано оператором или нет")
    if not phrase.strip() or "\n" in phrase:
        raise LhError("input", "Нужна фраза «что сделано» — одна строка")
    if not link.strip() or "\n" in link:
        raise LhError("input", "Нужна своя ссылка проекта — одна строка")
    clean = [tag.strip() for tag in tags if tag.strip()]
    if len(clean) < 2 or len(clean) > 3 or len(set(clean)) != len(clean):
        raise LhError("input", "Нужны 2 или 3 разные метки")
    if any("\n" in tag for tag in clean):
        raise LhError("input", "Метка — одна строка")
    if paragraph_by != "нет" and not paragraph.strip():
        raise LhError("input", "Нужен абзац, либо paragraph_by «нет»")
    if "\n" in paragraph:
        raise LhError("input", "Абзац — одна строка")
    if deadline and not _DATE.match(deadline):
        raise LhError("input", "Срок — дата ГГГГ-ММ-ДД")


def _write_record(path: Path, meta: Dict[str, Any]) -> None:
    stored = {key: value for key, value in meta.items() if not key.startswith("_") and key != "number"}
    text = render_front_matter(stored)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def public(meta: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in meta.items() if not key.startswith("_")}


def open_project(data: Path, course: str, phrase: str, tags: List[str], link: str, paragraph: str,
                 paragraph_by: str, deadline: str = "") -> Dict[str, Any]:
    _check_fields(phrase, tags, link, paragraph, paragraph_by, deadline)
    folder = _dir(data, course)
    numbers = [int(p.stem) for p in folder.glob("*.md") if p.stem.isdigit() and not p.name.endswith(".event.md")]
    number = max(numbers, default=0) + 1
    meta = {
        "status": "назначен",
        "handed": "нет",
        "phrase": phrase.strip(),
        "tags": [tag.strip() for tag in tags if tag.strip()],
        "link": link.strip(),
        "paragraph": paragraph.strip(),
        "paragraph_by": paragraph_by,
        "event_id": "",
    }
    if deadline:
        meta["deadline"] = deadline
    path = folder / f"{number}.md"
    _write_record(path, meta)
    meta["number"] = number
    return public(meta)


def _moment(when: datetime) -> str:
    """Время как оно записано. Смещение не переписывается: от него зависит номер события."""
    if when.tzinfo is None:
        when = when.astimezone()
    return when.replace(microsecond=0).isoformat()


def _header(meta: Dict[str, Any], when: datetime, machine: str) -> Dict[str, Any]:
    return {
        "format": 1,
        "time": _moment(when),
        "hub": "learning-hub",
        "project": "Learning-hub",
        "type": "изучено",
        "level": "можно хабам",
        "tags": _as_list(meta.get("tags")),
        "link": str(meta.get("link") or ""),
        "paragraph_by": str(meta.get("paragraph_by") or ""),
        "fixes": None,
        "hide": False,
        "machine": machine,
    }


def _write_event(meta: Dict[str, Any], when: datetime, machine: str) -> str:
    path = meta["_path"]
    event = _event_path(path)
    if event.is_file():
        return str(meta.get("event_id") or "")
    _check_fields(str(meta.get("phrase") or ""), _as_list(meta.get("tags")), str(meta.get("link") or ""),
                  str(meta.get("paragraph") or ""), str(meta.get("paragraph_by") or ""),
                  str(meta.get("deadline") or ""))
    event_id, text = event_text(_header(meta, when, machine), str(meta["phrase"]), str(meta.get("paragraph") or ""))
    tmp = event.with_name(event.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(event)
    meta["event_id"] = event_id
    meta["status"] = "сдан"
    meta["passed_at"] = _moment(when)
    _write_record(path, meta)
    return event_id


def _passed_at(data: Path, course: str, number: int) -> Optional[datetime]:
    events, _ = journal.read_all(data)
    found = None
    for ev in events:
        if ev.type != "final_project" or ev.course != course:
            continue
        if str(ev.data.get("status")) != "сдан":
            continue
        if "number" in ev.data and int(ev.data["number"]) != number:
            continue
        found = ev.ts
    return found


def pass_project(data: Path, course: str, number: int) -> Dict[str, Any]:
    path = _path(data, course, number)
    if not path.is_file():
        raise LhError("input", f"Итогового проекта {number} у курса «{course}» нет")
    meta = _read(path)
    event = _event_path(path)
    if event.is_file():
        return public(meta)
    machine = feed_machine(data)
    when = _passed_at(data, course, number) or datetime.now().astimezone()
    if meta.get("passed_at"):
        when = datetime.fromisoformat(str(meta["passed_at"]))
    event_id = _write_event(meta, when, machine)
    journal.append(data, "final_project", course, data={"status": "сдан", "number": number, "event_id": event_id})
    return public(_read(path))


def assemble_pending(data: Path) -> List[int]:
    """Сданные без файла события — собрать сейчас. Уже записанный файл не трогать."""
    made: List[int] = []
    root = data / "courses"
    if not root.is_dir():
        return made
    machine = None
    for course_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        projects = course_dir / "projects"
        if not projects.is_dir():
            continue
        for path in sorted(projects.glob("*.md")):
            if not path.stem.isdigit() or path.name.endswith(".event.md"):
                continue
            if _event_path(path).is_file():
                continue
            meta = _read(path)
            if meta.get("status") != "сдан":
                continue
            if machine is None:
                machine = feed_machine(data)
            when = _passed_at(data, course_dir.name, int(path.stem)) or datetime.now().astimezone()
            if meta.get("passed_at"):
                when = datetime.fromisoformat(str(meta["passed_at"]))
            _write_event(meta, when, machine)
            made.append(int(path.stem))
    return made


def mark_handed(data: Path, course: str, number: int) -> None:
    path = _path(data, course, number)
    meta = _read(path)
    if meta.get("handed") == "да":
        return
    meta["handed"] = "да"
    _write_record(path, meta)


def iter_unhanded(data: Path) -> List[Dict[str, Any]]:
    """Сданные, которые ещё не отданы в ленту. Файл события к этому моменту уже должен быть."""
    out = []
    root = data / "courses"
    if not root.is_dir():
        return out
    for course_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        projects = course_dir / "projects"
        if not projects.is_dir():
            continue
        for path in sorted(p for p in projects.glob("*.md") if p.stem.isdigit()):
            meta = _read(path)
            if meta.get("status") == "сдан" and meta.get("handed") != "да":
                meta["course"] = course_dir.name
                out.append(meta)
    return out
