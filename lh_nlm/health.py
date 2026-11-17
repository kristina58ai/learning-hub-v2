"""Проверка здоровья и разбор ошибок в виды ответа (AS §7.3, §10, D-30).

Исполнитель-библиотека сам переводит свои исключения в `LayerError`; здесь — страховка для всего, что
пришло без вида: сетевые и таймауты → unavailable, следы регионального шлюза → vpn, прочее → library.
Имена классов сравниваются строками — слой не импортирует notebooklm-py и httpx (AS §14).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict

from .executors.base import Executor
from .response import LayerError

GATE_MARKERS = ("location=unsupported", "access gate")
NETWORK_NAMES = {
    "ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout", "TimeoutException",
    "RemoteProtocolError", "ReadError", "NetworkError", "RPCTimeoutError", "TransportError",
}
LOGIN_NAMES = {"AuthError", "AuthExtractionError"}
LIMIT_NAMES = {"RateLimitError"}


def _names(exc: BaseException) -> set:
    return {c.__name__ for c in type(exc).__mro__}


def classify(exc: BaseException) -> LayerError:
    """Любое исключение → LayerError с видом и текстом для оператора; подробность — в detail (журнал)."""
    if isinstance(exc, LayerError):
        return exc
    text = str(exc)
    names = _names(exc)
    detail = f"{type(exc).__name__}: {text}"[:500]
    if any(m in text for m in GATE_MARKERS):
        return LayerError("vpn", detail=detail)
    if names & LOGIN_NAMES or "Authentication expired" in text:
        return LayerError("login", detail=detail)
    if names & LIMIT_NAMES:
        return LayerError("limit", detail=detail)
    if (isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)) or names & NETWORK_NAMES):
        return LayerError("unavailable", detail=detail)
    return LayerError("library", f"Сбой библиотеки NotebookLM: {type(exc).__name__} — подробности в журнале слоя",
                      detail=detail)


async def check(executor: Executor) -> Dict[str, Any]:
    """Тело команды health (подключение уже открыто вызывающим): вход и шлюз пройдены, смотрим лимит и язык."""
    acc = await executor.account()
    limit = acc.get("limit") or None
    if limit and limit.get("remaining_percent") is not None and float(limit["remaining_percent"]) <= 0:
        until = limit.get("resets_at") or "сброса окна"
        raise LayerError("limit", f"Лимит NotebookLM исчерпан до {until} — колода на вечер вчерашняя")
    return {"vpn": "ok", "login": "ok", "limit": limit, "language": acc.get("language"),
            "executor": executor.name}
