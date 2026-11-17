"""Локальный реестр заказов генерации: заказ → id артефакта, пока NotebookLM не дал ему нашего названия.

Основная защита от дублей — название артефакта в блокноте (D-27, D-23): его видят обе машины.
Реестр страхует короткий промежуток между заказом и переименованием (переименование могло не пройти,
пока артефакт собирается). Файл — `<локальная папка>\\jobs.json`; пропал — ничего не ломается.
"""
from __future__ import annotations

import json
from typing import Dict, Optional

from .config import local_dir


def _path():
    return local_dir() / "jobs.json"


def _load() -> Dict[str, str]:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, str]) -> None:
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def key(notebook_id: str, kind: str, name: str) -> str:
    return f"{notebook_id}|{kind}|{name}"


def get(k: str) -> Optional[str]:
    return _load().get(k)


def put(k: str, artifact_id: str) -> None:
    data = _load()
    data[k] = artifact_id
    _save(data)


def drop(k: str) -> None:
    data = _load()
    if data.pop(k, None) is not None:
        _save(data)
