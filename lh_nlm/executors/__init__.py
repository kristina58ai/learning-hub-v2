"""Исполнители слоя команд (C4). notebooklm-py импортируется только в `library.py` (AS §14)."""
from __future__ import annotations

from .base import Executor


def default_executor() -> Executor:
    """Исполнитель по умолчанию — библиотека notebooklm-py (импорт здесь, чтобы тесты её не требовали)."""
    from .library import LibraryExecutor

    return LibraryExecutor()
