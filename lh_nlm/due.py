"""Темы со сроком для колоды (D-29): `python -m lh due <дата> --json` или файл `--due-file`.

Контракт вывода lh (ветка «Расписание хаба»): JSON-список `[{"course": "<курс>", "topics": ["<тема>", …]}]`;
допускается и обёртка `{"ok": true, "data": [...]}`. Слой расписание не считает (AS §3.2).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .response import LayerError

REPO_ROOT = Path(__file__).resolve().parents[1]
LH_TIMEOUT_S = 15  # входит в бюджет команды deck (~60 с)


def parse(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, dict) and isinstance(raw.get("data"), list):
        raw = raw["data"]
    if not isinstance(raw, list):
        raise ValueError("ожидался список курсов")
    out = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("course"), str):
            raise ValueError("у элемента нет course")
        topics = item.get("topics") or []
        if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
            raise ValueError(f"topics курса {item['course']} — не список строк")
        topics = [t.strip() for t in topics if t.strip()]
        if item["course"].strip():
            out.append({"course": item["course"].strip(), "topics": topics})
    return out


def load(day: str, due_file: Optional[str] = None, due_list: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Темы со сроком: переданный список (из чата урока) → файл → `lh due`."""
    if due_list is not None:
        try:
            return parse(due_list)
        except ValueError as e:
            raise LayerError("library", f"Список тем со сроком не по контракту: {e}", retry=False)
    if due_file:
        try:
            return parse(json.loads(Path(due_file).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            raise LayerError("library", f"Файл тем со сроком не прочитан: {e}", retry=False)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")  # вывод lh — UTF-8, не кодировка Windows
    try:
        # stdin=DEVNULL: под MCP-сервером вход — канал протокола, дочерний процесс его не читает
        proc = subprocess.run([sys.executable, "-m", "lh", "due", day, "--json"], cwd=str(REPO_ROOT),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, timeout=LH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LayerError("library", f"Расписание хаба (lh) не ответило: {e} — передай темы файлом --due-file",
                         retry=False)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [""]
        raise LayerError("library", "Расписание хаба (lh) недоступно — передай темы со сроком файлом --due-file",
                         retry=False, detail=tail[0][:300])
    try:
        return parse(json.loads(proc.stdout or ""))
    except (ValueError, TypeError) as e:
        raise LayerError("library", f"Ответ lh due не по контракту: {e}", retry=False)
