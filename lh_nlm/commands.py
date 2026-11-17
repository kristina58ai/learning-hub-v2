"""Команды слоя (AS §7.4) и обёртка выполнения (§7.1, §10).

Каждая команда идёт через `Layer.run`: подключение (здесь ловятся шлюз и вход) → тело команды →
единый ответ. Один повтор при `unavailable`, бюджет ~60 с на вызов (Cowork ждёт 80 с, F-04),
всё — в журнал слоя. Исполнитель живёт, пока жив `Layer` (сервер) или одна команда (CLI).
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from . import health as health_mod
from .config import COMMAND_BUDGET_S, SOURCE_LIMIT, SOURCE_WARN_FROM, get_logger, notebook_title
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

    # --- общее ---
    @staticmethod
    async def course_notebook(ex: Executor, course: str, create: bool = True):
        """Блокнот курса «LH · <курс>»: найти по названию, при отсутствии — создать (D-28). → (блокнот, создан?)"""
        title = notebook_title(course)
        for nb in await ex.list_notebooks():
            if nb.title == title:
                return nb, False
        if not create:
            raise LayerError("library", f"Блокнот курса «{course}» не найден — сначала notebook_ensure")
        return await ex.create_notebook(title), True

    # --- команды ---
    async def health(self) -> Dict[str, Any]:
        """VPN, вход, лимит (AS §7.4 health)."""
        return await self.run("health", health_mod.check)

    async def notebook_ensure(self, course: str) -> Dict[str, Any]:
        """Найти или создать блокнот курса; номер возвращается, в файл курса его пишет lh (D-28)."""
        async def body(ex: Executor):
            nb, created = await self.course_notebook(ex, course)
            return {"course": course, "notebook_id": nb.id, "title": nb.title, "created": created,
                    "sources_count": nb.sources_count}

        return await self.run("notebook_ensure", body)

    async def source_add(self, course: str, target: str) -> Dict[str, Any]:
        """Одобренный источник (R-16 — одобряет вызывающий): ссылка или файл. С 45-го — предупреждение, на 50 — отказ."""
        async def body(ex: Executor):
            target_s = (target or "").strip()
            is_file = Path(target_s).is_file()
            if not is_file and not target_s.lower().startswith(("http://", "https://")):
                raise LayerError("library", "Источник — ссылка http(s) или путь к существующему файлу", retry=False)
            nb, _ = await self.course_notebook(ex, course)
            sources = await ex.list_sources(nb.id)
            if not is_file:
                for s in sources:
                    if s.url and s.url.rstrip("/") == target_s.rstrip("/"):
                        return {"course": course, "notebook_id": nb.id, "source_id": s.id, "title": s.title,
                                "status": "exists", "sources_count": len(sources), "warning": None}
            if len(sources) >= SOURCE_LIMIT:
                raise LayerError("limit", f"В блокноте курса уже {len(sources)} источников — предел бесплатного плана "
                                          f"({SOURCE_LIMIT}). Новый источник не добавлен", retry=False)
            s = await ex.add_source(nb.id, target_s, is_file)
            count = len(sources) + 1
            warning = None
            if count >= SOURCE_WARN_FROM:
                warning = (f"В блокноте курса {count} источников из {SOURCE_LIMIT}: место заканчивается — "
                           "добавляй только самое нужное")
            return {"course": course, "notebook_id": nb.id, "source_id": s.id, "title": s.title,
                    "status": s.status or "added", "sources_count": count, "warning": warning}

        return await self.run("source_add", body)
