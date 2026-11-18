"""Журнал событий (AS §6.2, §10, §12.4): `journal/<машина>/<ГГГГ-ММ>.jsonl`, только дописывается.

- Первая строка файла — `{"format": 1}`; другая версия — отказ (миграции — AS §6.4).
- Запись — одной строкой за один вызов; если прошлая строка оборвана (нет перевода строки), сначала перевод.
- Без `.machine` журнал не пишется: каждая машина пишет только в свою папку — конфликтов слияния нет.
- Чтение — журналы всех машин; оборванная или битая строка пропускается с предупреждением.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import JOURNAL_FORMAT, LhError, machine_name
from .events import validate


@dataclass
class Event:
    ts: datetime
    machine: str
    type: str
    course: Optional[str]
    topic: Optional[str]
    data: Dict[str, Any]
    seq: int = 0  # порядок внутри файла — для одинаковых ts

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"ts": self.ts.isoformat(timespec="seconds"), "machine": self.machine, "type": self.type}
        if self.course:
            d["course"] = self.course
        if self.topic:
            d["topic"] = self.topic
        d["data"] = self.data
        return d


def parse_ts(value: str) -> datetime:
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    ts = datetime.fromisoformat(v)
    return ts if ts.tzinfo else ts.astimezone()


def now() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def append(data_root: Path, etype: str, course: Optional[str] = None, topic: Optional[str] = None,
           data: Optional[Dict[str, Any]] = None, ts: Optional[datetime] = None) -> Event:
    machine = machine_name(data_root)
    if not machine:
        raise LhError("data", "Нет файла .machine в папке данных — журнал не пишется (установка машины: lh init --machine)")
    payload = validate(etype, course, topic, data)
    ev = Event(ts or now(), machine, etype, course, topic, payload)
    folder = data_root / "journal" / machine
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{ev.ts:%Y-%m}.jsonl"
    line = json.dumps(ev.to_dict(), ensure_ascii=False, separators=(",", ":"))
    prefix = ""
    if not f.exists() or f.stat().st_size == 0:
        prefix = json.dumps({"format": JOURNAL_FORMAT}) + "\n"
    else:
        with f.open("rb") as fh:
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                prefix = "\n"  # прошлая строка оборвана — новая начнётся с новой строки
    with f.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(prefix + line + "\n")
        fh.flush()
    return ev


def read_all(data_root: Path) -> Tuple[List[Event], List[str]]:
    """События всех машин по времени (ts, машина, порядок в файле) и предупреждения о пропущенных строках."""
    events: List[Event] = []
    warnings: List[str] = []
    root = data_root / "journal"
    if not root.is_dir():
        return events, warnings
    for f in sorted(root.glob("*/*.jsonl")):
        machine = f.parent.name
        with f.open(encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        for i, raw in enumerate(lines):
            line = raw.strip()
            if not line:
                continue
            where = f"{f.parent.name}/{f.name}:{i + 1}"
            try:
                obj = json.loads(line)
            except ValueError:
                warnings.append(f"{where}: строка не разобрана — пропущена")
                continue
            if not isinstance(obj, dict):
                warnings.append(f"{where}: строка — не объект события — пропущена")
                continue
            if i == 0 and "format" in obj and "type" not in obj:
                if obj["format"] != JOURNAL_FORMAT:
                    raise LhError("data", f"{where}: формат журнала {obj['format']}, а программа знает "
                                          f"{JOURNAL_FORMAT} — нужен перевод (AS §6.4)")
                continue
            if i == 0:
                warnings.append(f"{where}: нет строки версии формата — читается как формат {JOURNAL_FORMAT}")
            try:
                data = obj.get("data") or {}
                course, topic, etype = obj.get("course"), obj.get("topic"), obj["type"]
                if not (isinstance(data, dict) and isinstance(etype, str)
                        and all(x is None or isinstance(x, str) for x in (course, topic))):
                    raise TypeError("поля не того типа")
                ev = Event(parse_ts(obj["ts"]), str(obj.get("machine") or machine), etype, course, topic, data, i)
            except (KeyError, TypeError, ValueError, AttributeError):
                warnings.append(f"{where}: событие без ts или type или с полями не того типа — пропущено")
                continue
            events.append(ev)
    events.sort(key=lambda e: (e.ts, e.machine, e.seq))
    return events, warnings
