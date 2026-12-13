"""Очередь неотправленных отметок «взято» (D-62, D-64).

Файл `LH_DATA/outbox/takes/<id события>.md`: номер события, «задание», время, машина.
Имени проекта нет. Пишет `feed_take`, когда лента недоступна. Отправляет `sync_push`,
не `outbox_flush`. Отмена, пока файл здесь, удаляет его и ленту не зовёт.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from .config import data_dir, machine_name
from .response import LayerError

_BAD = re.compile(r"[\\/\n\r\x00]")


def queue_dir(create: bool = False) -> Path:
    root = data_dir(required=True)
    folder = root / "outbox" / "takes"
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def check_event(event: str) -> str:
    event = (event or "").strip()
    if not event or _BAD.search(event) or event in (".", ".."):
        raise LayerError("library", "Нужен номер события ленты", retry=False)
    return event


def path_of(event: str) -> Path:
    return queue_dir(create=False) / f"{check_event(event)}.md"


def put(event: str) -> Tuple[Path, bool]:
    """Положить отметку в очередь. Файл уже есть — второй не пишется."""
    event = check_event(event)
    folder = queue_dir(create=True)
    path = folder / f"{event}.md"
    if path.is_file():
        return path, False
    now = datetime.now().astimezone().replace(microsecond=0).isoformat()
    lines = ["---", f"event: {event}", "used_as: задание", f"created: {now}",
             f"machine: {machine_name()}", "---", ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return path, True


def pending() -> List[Path]:
    folder = queue_dir(create=False)
    if not folder.is_dir():
        return []
    return sorted(folder.glob("*.md"))


def read_event(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("event:"):
            return line.split(":", 1)[1].strip()
    return path.stem


def drop(event: str) -> Optional[Path]:
    """Удалить отметку из очереди. Файла нет — None."""
    try:
        path = path_of(event)
    except LayerError:
        raise
    if not path.is_file():
        return None
    path.unlink()
    return path
