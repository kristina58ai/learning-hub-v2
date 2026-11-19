"""Очередь неотправленных конспектов (FS R-22, AS §4: `LH_DATA/outbox/conspects/<id>.md`).

Файл: заголовок между строками `---` (course, topic, title, created, machine), дальше — текст конспекта.
Пишет `conspect_save`, когда NotebookLM недоступен или у курса ещё нет блокнота (D-51); читает и удаляет после
отправки `outbox_flush` (конспект курса без блокнота остаётся в очереди).
Папка живёт в репозитории данных — конспект с ноутбука может уйти с ПК после синхронизации.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List

from .config import data_dir, machine_name

FIELDS = ("course", "topic", "title", "created", "machine")


@dataclass
class QueuedConspect:
    path: Path
    course: str
    topic: str
    title: str
    text: str
    created: str = ""
    machine: str = ""


def outbox_dir(create: bool = False) -> Path:
    d = data_dir(required=True) / "outbox" / "conspects"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(text: str) -> str:
    s = re.sub(r"[^\w-]+", "-", text.lower(), flags=re.UNICODE).strip("-")
    return s[:40] or "konspekt"


def put(course: str, topic: str, title: str, text: str) -> Path:
    now = datetime.now().replace(microsecond=0)
    digest = hashlib.sha1(f"{course}\n{title}\n{text}".encode("utf-8")).hexdigest()[:8]
    path = outbox_dir(create=True) / f"{now:%Y%m%d-%H%M%S}-{_slug(course)}-{digest}.md"
    head = {"course": course, "topic": topic, "title": title, "created": now.isoformat(),
            "machine": machine_name()}
    lines = ["---"] + [f"{k}: {head[k].replace(chr(10), ' ')}" for k in FIELDS] + ["---", text]
    path.write_text("\n".join(lines) + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
    return path


def read(path: Path) -> QueuedConspect:
    raw = path.read_text(encoding="utf-8")
    lines = raw.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"нет заголовка: {path.name}")
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    head = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        head[key.strip()] = value.strip()
    text = "\n".join(lines[end + 1:]).rstrip("\n")
    return QueuedConspect(path, head.get("course", ""), head.get("topic", ""), head.get("title", ""), text,
                          head.get("created", ""), head.get("machine", ""))


def pending() -> List[Path]:
    d = outbox_dir(create=False)
    return sorted(d.glob("*.md")) if d.is_dir() else []
