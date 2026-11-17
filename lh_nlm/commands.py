"""Команды слоя (AS §7.4) и обёртка выполнения (§7.1, §10).

Каждая команда идёт через `Layer.run`: подключение (здесь ловятся шлюз и вход) → тело команды →
единый ответ. Один повтор при `unavailable`, бюджет ~60 с на вызов (Cowork ждёт 80 с, F-04),
всё — в журнал слоя. Исполнитель живёт, пока жив `Layer` (сервер) или одна команда (CLI).
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Optional

from . import health as health_mod
from .config import COMMAND_BUDGET_S, get_logger
from .executors.base import Executor
from .response import LayerError, ok

Body = Callable[[], Awaitable[Any]]


class Layer:
    def __init__(self, executor_factory: Optional[Callable[[], Executor]] = None,
                 budget_s: float = COMMAND_BUDGET_S):
        if executor_factory is None:
            from .executors import default_executor

            executor_factory = default_executor
        self._factory = executor_factory
        self.budget_s = budget_s
        self.executor: Optional[Executor] = None
        self._opened = False
        self.log = get_logger()

    # --- подключение ---
    async def _connect(self) -> Executor:
        if self.executor is None:
            self.executor = self._factory()
        if not self._opened:
            await self.executor.open()
            self._opened = True
        return self.executor

    async def _reset(self) -> None:
        """Сбросить подключение (после vpn/login/unavailable следующая команда подключится заново)."""
        ex, self.executor, self._opened = self.executor, None, False
        if ex is not None:
            try:
                await ex.close()
            except Exception as e:  # закрытие не должно ломать ответ
                self.log.warning("close после сбоя: %s", e)

    async def close(self) -> None:
        await self._reset()

    # --- обёртка ---
    async def run(self, name: str, body: Callable[[Executor], Awaitable[Any]], *, google: bool = True,
                  retry_unavailable: bool = True) -> Dict[str, Any]:
        start = time.monotonic()
        attempt = 0
        self.log.info("команда %s: начало", name)
        while True:
            remaining = self.budget_s - (time.monotonic() - start)
            try:
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                if google:
                    ex = await asyncio.wait_for(self._connect(), timeout=remaining)
                    remaining = self.budget_s - (time.monotonic() - start)
                    data = await asyncio.wait_for(body(ex), timeout=max(remaining, 0.001))
                else:
                    data = await asyncio.wait_for(body(None), timeout=remaining)  # type: ignore[arg-type]
                self.log.info("команда %s: ок за %.1f с", name, time.monotonic() - start)
                return ok(data)
            except asyncio.TimeoutError:
                e = LayerError("unavailable",
                               f"Команда {name} не уложилась в {int(self.budget_s)} с — NotebookLM отвечает медленно, "
                               "повтори позже", retry=True)
            except Exception as exc:  # noqa: BLE001 — всё превращается в вид ошибки
                e = health_mod.classify(exc)
            self.log.warning("команда %s: %s (%s)", name, e.kind, e.detail or e.message_ru)
            if google and e.kind in ("vpn", "login", "unavailable"):
                await self._reset()
            if e.kind == "unavailable" and retry_unavailable and attempt == 0 \
                    and self.budget_s - (time.monotonic() - start) > 5:
                attempt += 1
                self.log.info("команда %s: повтор после unavailable", name)
                continue
            return e.to_response()

    # --- команды ---
    async def health(self) -> Dict[str, Any]:
        """VPN, вход, лимит (AS §7.4 health)."""
        return await self.run("health", health_mod.check)
