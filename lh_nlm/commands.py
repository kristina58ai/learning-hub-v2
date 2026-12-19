"""Команды слоя (AS §7.4) и обёртка выполнения (§7.1, §10).

Каждая команда идёт через `Layer.run`: подключение (здесь ловятся шлюз и вход) → тело команды →
единый ответ. Один повтор при `unavailable`, бюджет ~60 с на вызов (Cowork ждёт 80 с, F-04),
всё — в журнал слоя. Исполнитель живёт, пока жив `Layer` (сервер) или одна команда (CLI).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from . import due as due_mod
from . import calendar_feed
from . import feed as feed_mod
from . import health as health_mod
from . import jobs, outbox
from . import sync as sync_mod
from . import takes as takes_mod
from .config import (COMMAND_BUDGET_S, SOURCE_LIMIT, SOURCE_WARN_FROM, get_logger, local_dir,
                     notebook_title)
from .executors.base import DONE, IN_PROGRESS, Executor
from .response import LayerError, err, ok

#: Сбои связи, при которых конспект уходит в очередь, а не теряется (R-22).
QUEUE_ON = ("vpn", "login", "limit", "unavailable")
#: Пауза перед единственным повтором при unavailable (прерывистый permission denied проходит при повторе, T-13).
RETRY_PAUSE_S = 2.0


def order_mark(name: str) -> str:
    """Метка заказа в тексте instructions: по ней слой узнаёт свой артефакт после того, как NotebookLM
    переписал название (T-12). Одинакова на обеих машинах — дубля не будет и с другой машины."""
    return f"Набор «{name}»"


#: Статус курса, у которого ещё нет блокнота (D-51): колода и материалы его пропускают, конспект ждёт в очереди.
NO_NOTEBOOK = "no_notebook"


def no_notebook_message(course: str, empty: bool = False) -> str:
    if empty:
        return (f"В блокноте курса «{course}» ещё нет источников — их добавляет Методист на шаге «блокнот и "
                "источники» старта курса (source_add); без них колоду и материалы не из чего строить")
    return (f"Блокнот курса «{course}» ещё не заведён — его заводит Методист на шаге «блокнот и источники» "
            "старта курса (notebook_ensure)")


def safe_name(text: str, limit: int = 60) -> str:
    """Имя файла или папки Windows из заголовка: без запрещённых символов, не длиннее limit."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (text or "").strip()).strip(" ._")
    return s[:limit].rstrip(" ._") or "без-названия"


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
                  retry_unavailable: bool = True, budget_s: Optional[float] = None) -> Dict[str, Any]:
        """Подключение (шлюз и вход ловятся здесь; в сервере — один раз, дальше вид ошибки даёт сам вызов) →
        тело → единый ответ. Один повтор через 2 с: при unavailable и при неизвестном сбое (AS §7.3 «library —
        прочее после одного повтора»); своя проверка (LayerError library) не повторяется."""
        budget = self.budget_s if budget_s is None else budget_s
        start = time.monotonic()
        attempt = 0
        self.log.info("команда %s: начало", name)
        while True:
            remaining = budget - (time.monotonic() - start)
            unknown = False
            try:
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                if google:
                    ex = await asyncio.wait_for(self._connect(), timeout=remaining)
                    remaining = budget - (time.monotonic() - start)
                    data = await asyncio.wait_for(body(ex), timeout=max(remaining, 0.001))
                else:
                    data = await asyncio.wait_for(body(None), timeout=remaining)  # type: ignore[arg-type]
                self.log.info("команда %s: ок за %.1f с", name, time.monotonic() - start)
                return ok(data)
            except asyncio.TimeoutError:
                if google:
                    e = LayerError("unavailable", f"Команда {name} не уложилась в {int(self.budget_s)} с — NotebookLM "
                                                  "отвечает медленно, повтори позже", retry=True)
                else:
                    e = LayerError("sync", f"Команда {name} не уложилась в {int(self.budget_s)} с — нет связи "
                                           "с GitHub? Повтори позже", retry=True)
            except Exception as exc:  # noqa: BLE001 — всё превращается в вид ошибки
                unknown = not isinstance(exc, LayerError)
                e = health_mod.classify(exc)
            self.log.warning("команда %s: %s (%s)", name, e.kind, e.detail or e.message_ru)
            if google and e.kind in ("vpn", "login", "unavailable"):
                await self._reset()
            retryable = (e.kind == "unavailable" and retry_unavailable) or (google and unknown and e.kind == "library")
            if retryable and attempt == 0 and budget - (time.monotonic() - start) > 5 + RETRY_PAUSE_S:
                attempt += 1
                self.log.info("команда %s: повтор после %s через %.0f с", name, e.kind, RETRY_PAUSE_S)
                await asyncio.sleep(RETRY_PAUSE_S)
                continue
            return e.to_response()

    # --- общее ---
    @staticmethod
    async def find_notebook(ex: Executor, course: str):
        """Блокнот курса «LH · <курс>» по названию или None — без создания (D-51)."""
        title = notebook_title(course)
        return next((nb for nb in await ex.list_notebooks() if nb.title == title), None)

    @staticmethod
    async def has_sources(ex: Executor, nb) -> bool:
        """В блокноте есть источники: колоду и материалы строят только по ним (D-51). Ноль в списке блокнотов —
        перепроверка списком источников (счётчик в списке блокнотов может быть не заполнен)."""
        return nb.sources_count > 0 or bool(await ex.list_sources(nb.id))

    @classmethod
    async def course_notebook(cls, ex: Executor, course: str, create: bool = True):
        """Блокнот курса «LH · <курс>»: найти по названию, при отсутствии — создать (D-28). → (блокнот, создан?)
        Создают только notebook_ensure и source_add — шаг «блокнот и источники» старта курса (D-51)."""
        nb = await cls.find_notebook(ex, course)
        if nb is not None:
            return nb, False
        if not create:
            raise LayerError("library", f"Блокнот курса «{course}» не найден — сначала notebook_ensure")
        return await ex.create_notebook(notebook_title(course)), True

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
            for s in sources:
                same = (s.url and s.url.rstrip("/") == target_s.rstrip("/")) if not is_file \
                    else (not s.url and s.title in (Path(target_s).name, Path(target_s).stem))
                if same:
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

    @staticmethod
    def conspect_title(topic: str, day: Optional[str] = None) -> str:
        topic = (topic or "").strip()
        if not topic:
            raise LayerError("library", "Не указана тема конспекта")
        return f"{topic} · {day or date.today().isoformat()}"

    async def _save_note(self, ex: Executor, course: str, title: str, text: str) -> Dict[str, Any]:
        """Заметка-конспект без дубля: заметка с тем же заголовком уже есть — не создаём вторую.
        Блокнота у курса нет — статус no_notebook, блокнот не заводится (D-51)."""
        nb = await self.find_notebook(ex, course)
        if nb is None:
            return {"status": NO_NOTEBOOK, "course": course, "notebook_id": None, "title": title}
        for n in await ex.list_notes(nb.id):
            if n.title == title:
                return {"status": "exists", "course": course, "notebook_id": nb.id, "note_id": n.id, "title": title}
        n = await ex.create_note(nb.id, title, text)
        return {"status": "saved", "course": course, "notebook_id": nb.id, "note_id": n.id, "title": title}

    async def conspect_save(self, course: str, topic: str, text: str, day: Optional[str] = None) -> Dict[str, Any]:
        """Конспект урока заметкой в блокнот курса (R-12). NotebookLM недоступен или блокнота курса ещё нет (D-51) —
        в outbox, урок идёт дальше (R-22)."""
        try:
            title = self.conspect_title(topic, day)
            notebook_title(course)
            if not (text or "").strip():
                raise LayerError("library", "Пустой конспект — нечего сохранять", retry=False)
        except LayerError as e:
            return e.to_response()

        async def body(ex: Executor):
            return await self._save_note(ex, course, title, text)

        r = await self.run("conspect_save", body)
        if r["ok"] and r["data"].get("status") == NO_NOTEBOOK:
            # блокнота ещё нет (D-51) — конспект ждёт в очереди, outbox_flush отправит его после шага «блокнот»
            reason = {"kind": NO_NOTEBOOK, "message_ru": no_notebook_message(course)}
            then = "уйдёт командой outbox_flush, когда блокнот курса будет заведён"
        elif r["ok"] or r["error"]["kind"] not in QUEUE_ON:
            return r
        else:
            reason = r["error"]
            then = "уйдёт командой outbox_flush, когда доступ вернётся"
        try:
            path = outbox.put(course, topic, title, text)
        except (LayerError, OSError) as e:
            why = e.message_ru if isinstance(e, LayerError) else f"запись не удалась ({e})"
            return err("library", f"{reason['message_ru']}. Конспект не сохранён и в очередь: {why} — "
                                  "сохрани текст вручную", retry=False)
        self.log.info("conspect_save: в outbox %s (%s)", path.name, reason["kind"])
        return ok({"status": "queued", "course": course, "title": title, "outbox_file": path.name,
                   "reason": reason["kind"], "message_ru": f"{reason['message_ru']}. Конспект в очереди — {then}"})

    async def order_or_check(self, ex: Executor, notebook_id: str, kind: str, name: str,
                             instructions: str, arts: Optional[list] = None) -> Dict[str, Any]:
        """Заказ по названию (D-27): готов — содержимое; собирается — статус; нет или не собрался — заказать.

        arts — уже полученный список артефактов этого вида (чтобы не просить его дважды).
        → {"status": ordered|in_progress|ready, "artifact_id", "title", "content"?, "note"?}
        """
        k = jobs.key(notebook_id, kind, name)
        mark = order_mark(name)
        if arts is None:
            arts = await ex.list_artifacts(notebook_id, kind)
        pending_id = jobs.get(k)
        # Свой заказ — по названию, по метке в тексте заказа (название NotebookLM переписывает при готовности,
        # T-12) или по номеру из локального реестра (если текст заказа в списке не пришёл).
        mine = [a for a in arts if a.title == name or mark in (a.prompt or "") or (pending_id and a.id == pending_id)]
        rank = {DONE: 0, "pending": 1, "in_progress": 1, "scheduled": 1}
        mine.sort(key=lambda a: rank.get(a.status, 2))
        best = mine[0] if mine else None
        if best is not None and best.status == DONE:
            if best.title != name:  # готовый — даём наше название (D-23: колода «<курс> ГГГГ-ММ-ДД»)
                try:
                    await ex.rename_artifact(notebook_id, best.id, name)
                except Exception as e:  # noqa: BLE001 — название косметика, узнаём по метке
                    self.log.info("переименование %s отложено: %s", best.id, e)
            try:
                content = await ex.download_artifact(notebook_id, best.id, kind)
            except LayerError as e:
                if e.kind != "unavailable":
                    raise
                # готово, но содержимое ещё не отдаётся (сразу после сборки) — для вызывающего это «собирается»
                return {"status": "in_progress", "artifact_id": best.id, "title": name,
                        "note": "собрано, содержимое ещё не отдаётся — повтори вызов"}
            jobs.drop(k)
            return {"status": "ready", "artifact_id": best.id, "title": name, "content": content}
        if best is not None and best.status in IN_PROGRESS:
            return {"status": "in_progress", "artifact_id": best.id, "title": name}
        note = "прошлый заказ не собрался — заказан заново" if best is not None else None
        g = await ex.generate(notebook_id, kind, f"{mark}. {instructions}")
        jobs.put(k, g.id)
        res = {"status": "ordered", "artifact_id": g.id, "title": name}
        if note:
            res["note"] = note
        return res

    async def _mind_map(self, ex: Executor, notebook_id: str, topic: str) -> Dict[str, Any]:
        """Майнд-карта «<тема> · карта» без дубля: по названию или по номеру из реестра (переименование могло не
        пройти — T-13); сборка синхронная, номер в реестр — сразу после неё, до переименования."""
        name = f"{topic} · карта"
        k = jobs.key(notebook_id, "mind_map", name)
        known = jobs.get(k)
        mm = next((m for m in await ex.list_mind_maps(notebook_id) if m.title == name or (known and m.id == known)),
                  None)
        if mm is None:
            mm = await ex.generate_mind_map(
                notebook_id, f"Схема по теме «{topic}»: ключевые идеи и связи между ними. На русском языке.", name, "ru")
            if mm.id:
                jobs.put(k, mm.id)
        if mm.title != name and mm.id:
            try:
                await ex.rename_mind_map(notebook_id, mm.id, name)
                mm.title = name
            except Exception as e:  # noqa: BLE001 — карта есть, название поставим при следующем вызове
                self.log.info("переименование карты %s отложено: %s", mm.id, e)
        if mm.title == name:
            jobs.drop(k)
        return {"status": "ready", "id": mm.id, "title": name, "tree": mm.tree}

    async def materials(self, course: str, topic: str) -> Dict[str, Any]:
        """Материалы урока до урока (R-23): тест и майнд-карта по теме, на русском. Повторный вызов — проверка."""
        async def body(ex: Executor):
            t = (topic or "").strip()
            if not t:
                raise LayerError("library", "Не указана тема материалов", retry=False)
            nb = await self.find_notebook(ex, course)
            if nb is None or not await self.has_sources(ex, nb):  # D-51: материалы не из чего строить
                return {"course": course, "topic": t, "notebook_id": nb.id if nb else None, "status": NO_NOTEBOOK,
                        "message_ru": no_notebook_message(course, empty=nb is not None)
                        + " — урок идёт без материалов NotebookLM"}
            await ex.ensure_language("ru")  # у теста нет своего языка — действует язык аккаунта (T-04)
            quiz = await self.order_or_check(
                ex, nb.id, "quiz", f"{t} · тест",
                f"Вопросы для мини-теста по теме «{t}». Только эта тема. Всё на русском языке.")
            mind_map = await self._mind_map(ex, nb.id, t)
            status = "ready" if quiz["status"] == "ready" else quiz["status"]
            return {"course": course, "topic": t, "notebook_id": nb.id, "status": status,
                    "quiz": quiz, "mind_map": mind_map}

        return await self.run("materials", body)

    async def deck(self, day: Optional[str] = None, due_file: Optional[str] = None,
                   due: Optional[list] = None) -> Dict[str, Any]:
        """Колода «на сегодня» (R-14, D-23): по колоде «<курс> ГГГГ-ММ-ДД» в блокноте каждого курса с темами
        со сроком. Повторный вызов за дату — статус, не второй заказ. Не собралась — указана вчерашняя.
        Темы — `due` (список из чата), `due_file` или `lh due <дата> --json` (D-29)."""
        try:
            d = date.fromisoformat(day) if day else date.today()
        except ValueError:
            return err("library", f"Дата колоды — в виде ГГГГ-ММ-ДД, получено «{day}»", retry=False)
        started = time.monotonic()
        try:
            # lh due — отдельный процесс; в потоке, чтобы не держать цикл событий сервера; его время — из бюджета
            loaded = await asyncio.to_thread(due_mod.load, d.isoformat(), due_file, due)
            courses = [c for c in loaded if c["topics"]]
        except LayerError as e:
            return e.to_response()
        except Exception as e:  # noqa: BLE001 — единый ответ и при неожиданном сбое чтения
            return err("library", f"Темы со сроком не получены: {type(e).__name__} — передай их файлом --due-file",
                       retry=False)
        if not courses:
            return ok({"date": d.isoformat(), "status": "nothing_due", "decks": [],
                       "message_ru": "Тем со сроком нет — колода на этот день не нужна"})
        yesterday = (d - timedelta(days=1)).isoformat()

        async def body(ex: Executor):
            await ex.ensure_language("ru")
            notebooks = {nb.title: nb for nb in await ex.list_notebooks()}  # один запрос на все курсы
            decks = []
            for c in courses:
                title = notebook_title(c["course"])
                nb = notebooks.get(title)
                name = f"{c['course']} {d.isoformat()}"
                if nb is None or not await self.has_sources(ex, nb):
                    # D-51: колоду без блокнота или без источников не заказываем, блокнот не заводим
                    decks.append({"course": c["course"], "notebook_id": nb.id if nb else None, "deck": name,
                                  "topics": c["topics"], "status": NO_NOTEBOOK,
                                  "message_ru": no_notebook_message(c["course"], empty=nb is not None)})
                    continue
                topics = ", ".join(f"«{t}»" for t in c["topics"])
                arts = await ex.list_artifacts(nb.id, "flashcards")
                y_name = f"{c['course']} {yesterday}"
                prev = [y_name for a in arts if a.status == DONE
                        and (a.title == y_name or order_mark(y_name) in (a.prompt or ""))]
                res = await self.order_or_check(
                    ex, nb.id, "flashcards", name,
                    f"Карточки для вечернего повторения по темам: {topics}. Только эти темы. Всё на русском языке.",
                    arts=arts)
                res.pop("content", None)  # колоду смотрят в приложении NotebookLM (D-06)
                entry = {"course": c["course"], "notebook_id": nb.id, "deck": name, "topics": c["topics"], **res}
                if res["status"] != "ready":
                    entry["fallback"] = prev[0] if prev else None
                decks.append(entry)
            statuses = {x["status"] for x in decks} - {NO_NOTEBOOK}
            if not statuses:
                overall = NO_NOTEBOOK  # ни у одного курса с темами нет блокнота
            else:
                overall = "ready" if statuses == {"ready"} else ("ordered" if "ordered" in statuses else "in_progress")
            return {"date": d.isoformat(), "status": overall, "decks": decks}

        return await self.run("deck", body, budget_s=self.budget_s - (time.monotonic() - started))

    async def export(self, course: str) -> Dict[str, Any]:
        """Выгрузка блокнота курса для ручного хранения (D-09, AS §12.6): заметки .md, список источников,
        metadata.json — в `<локальная папка>\\export\\<курс>\\<дата-время>\\`, вне репозиториев (D-22)."""
        async def body(ex: Executor):
            nb, _ = await self.course_notebook(ex, course, create=False)
            meta = await ex.notebook_metadata(nb.id)
            notes = await ex.list_notes(nb.id)
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            out = local_dir() / "export" / safe_name(course) / stamp
            (out / "notes").mkdir(parents=True, exist_ok=True)
            (out / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str),
                                               encoding="utf-8")
            sources = meta.get("sources") or []
            lines = [f"# Источники — {nb.title}", ""]
            for s in sources:
                title = s.get("title") or "(без названия)"
                lines.append(f"- {title}" + (f" — {s['url']}" if s.get("url") else "") +
                             (f" ({s['type']})" if s.get("type") else ""))
            (out / "sources.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            for i, n in enumerate(notes, 1):
                (out / "notes" / f"{i:03d}-{safe_name(n.title)}.md").write_text(
                    f"# {n.title}\n\n{n.content}\n", encoding="utf-8")
            return {"course": course, "notebook_id": nb.id, "path": str(out), "notes": len(notes),
                    "sources": len(sources)}

        return await self.run("export", body)

    async def auth_refresh(self) -> Dict[str, Any]:
        """Продление входа (RotateCookies) — раз в день заданием Windows (AS §3.1 C5); куки сохраняются."""
        async def body(ex: Executor):
            info = await ex.refresh_auth()
            return {"refreshed": True, **(info or {})}

        return await self.run("auth_refresh", body)

    def _take_journal(self, etype: str, event: str) -> None:
        """Постановка и отправка отметки — в журнал хаба. Сбой журнала отметку не отменяет."""
        try:
            from lh import journal
            from lh.config import data_dir as hub_data

            root = hub_data(required=False)
            if root is not None:
                journal.append(root, etype, data={"event": event})
        except Exception as exc:  # noqa: BLE001 — в журнал не пишем текст, в нём мог быть путь
            self.log.info("журнал %s не записан: %s", etype, type(exc).__name__)

    async def feed_summary(self) -> Dict[str, Any]:
        """Сводка ленты по подписке learning-hub. Это и вход хаба в ленту."""
        async def body(_ex: Any):
            try:
                reply = await asyncio.to_thread(feed_mod.summary)
            except feed_mod.FeedPrivate:
                return {"status": "declined", "events": [], "warnings": []}
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False)
            return {"events": reply.data.get("events") or [], "warnings": reply.warnings,
                    "version": reply.version}

        return await self.run("feed_summary", body, google=False, retry_unavailable=False)

    async def feed_knowledge(self, identifier: str = "", project: str = "", topic: str = "") -> Dict[str, Any]:
        """Approved shared facts for the lesson, with read access only."""
        async def body(_ex: Any):
            try:
                return await asyncio.to_thread(feed_mod.knowledge, identifier, project, topic)
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except (feed_mod.FeedPrivate, feed_mod.FeedRefused):
                raise LayerError("library", "Не удалось получить свежие утверждённые факты", retry=False) from None

        return await self.run("feed_knowledge", body, google=False, retry_unavailable=False)

    async def knowledge_submit(self, card: dict) -> Dict[str, Any]:
        async def body(_ex: Any):
            try:
                return await asyncio.to_thread(feed_mod.knowledge_submit, card)
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except feed_mod.FeedPrivate:
                raise LayerError("library", "Карточка недоступна для отправки", retry=False) from None
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False) from None

        return await self.run("knowledge_submit", body, google=False, retry_unavailable=False)

    async def feed_take(self, event: str) -> Dict[str, Any]:
        """Отметка «взято как задание». Лента недоступна — файл в очереди, урок не ждёт."""
        async def body(_ex: Any):
            event_id = takes_mod.check_event(event)
            try:
                reply = await asyncio.to_thread(feed_mod.take, event_id)
            except feed_mod.FeedPrivate:
                return {"status": "declined", "event": event_id}
            except feed_mod.FeedDown:
                _path, created = takes_mod.put(event_id)
                if created:
                    self._take_journal("take_queued", event_id)
                return {"status": "queued", "event": event_id}
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False)
            if reply.data.get("new") is not False:
                self._take_journal("take_sent", event_id)
            return {"status": "taken", "event": event_id, "new": reply.data.get("new", True)}

        return await self.run("feed_take", body, google=False, retry_unavailable=False)

    async def feed_untake(self, event: str) -> Dict[str, Any]:
        """Отмена. Пока отметка в очереди — файл удаляется, лента не зовётся."""
        async def body(_ex: Any):
            event_id = takes_mod.check_event(event)
            if takes_mod.drop(event_id) is not None:
                return {"status": "dropped", "event": event_id}
            try:
                await asyncio.to_thread(feed_mod.untake, event_id)
            except feed_mod.FeedPrivate:
                return {"status": "declined", "event": event_id}
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False)
            return {"status": "cancelled", "event": event_id}

        return await self.run("feed_untake", body, google=False, retry_unavailable=False)

    async def feed_calendar(self, course: str, kind: str, day: str, title: str,
                            link: str = "") -> Dict[str, Any]:
        """Пропуск записи календаря. В Google её ставит чат, после «да» оператора."""
        async def body(_ex: Any):
            title_text = " ".join((title or "").split())
            if not title_text:
                raise LayerError("library", "Нужен заголовок задачи — одна строка", retry=False)
            existing = calendar_feed.load(course, day, kind)
            if existing:
                existing["status"] = "same"
                return existing
            try:
                names = await asyncio.to_thread(feed_mod.private_names)
            except feed_mod.FeedPrivate:
                return {"status": "declined"}
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False)
            if feed_mod.hits_private(title_text, names) or (link and feed_mod.hits_private(link, names)):
                self.log.info("календарь не записан: не проходит проверку имён")
                return {"status": "declined"}
            try:
                reply = await asyncio.to_thread(feed_mod.calendar_entry, day, title_text, link)
            except feed_mod.FeedPrivate:
                return {"status": "declined"}
            except feed_mod.FeedDown as exc:
                raise feed_mod.as_layer_down(exc)
            except feed_mod.FeedRefused as exc:
                raise LayerError("library", exc.message_ru, retry=False)
            data = reply.data
            stored = {"title": title_text, "key": str(data.get("key") or ""),
                      "summary": str(data.get("summary") or title_text), "link": link}
            calendar_feed.save(course, day, kind, stored)
            return {"status": "ready", "course": course, "date": day, "kind": kind, **stored}

        return await self.run("feed_calendar", body, google=False, retry_unavailable=False)

    def flush_takes(self) -> Dict[str, int]:
        """Отправить очередь. Лента снова недоступна — файлы остаются, синхронизация не ломается."""
        sent = 0
        for path in takes_mod.pending():
            event_id = takes_mod.read_event(path)
            try:
                reply = feed_mod.take(event_id)
            except feed_mod.FeedDown:
                break
            except feed_mod.FeedPrivate:
                path.unlink(missing_ok=True)
                continue
            except feed_mod.FeedRefused:
                path.unlink(missing_ok=True)
                continue
            path.unlink(missing_ok=True)
            if reply.data.get("new") is not False:
                self._take_journal("take_sent", event_id)
            sent += 1
        return {"sent": sent, "left": len(takes_mod.pending())}

    def deliver_studied(self) -> Dict[str, int]:
        """Отдать файлы «изучено» без изменений. Имя из списка приватных не уходит и не пишется в журнал."""
        from lh import projects
        from lh.config import data_dir as hub_data

        empty = {"sent": 0, "left": 0, "held": 0}
        root = hub_data(required=False)
        if root is None:
            return empty
        try:
            projects.assemble_pending(root)
        except Exception as exc:  # noqa: BLE001
            self.log.info("сборка изучено не вышла: %s", type(exc).__name__)
        try:
            names = feed_mod.private_names()
        except (feed_mod.FeedDown, feed_mod.FeedPrivate, feed_mod.FeedRefused):
            self.log.info("список приватных имён не прочитан — изучено ждёт")
            return {"sent": 0, "left": len(projects.iter_unhanded(root)), "held": 0}
        sent = held = 0
        for meta in projects.iter_unhanded(root):
            event = meta["_path"].with_name(meta["_path"].stem + ".event.md")
            if not event.is_file():
                continue
            text = event.read_text(encoding="utf-8")
            if feed_mod.hits_private(text, names):
                held += 1
                self.log.info("изучено не отдано: не проходит проверку имён")
                continue
            try:
                feed_mod.announce(str(event))
            except feed_mod.FeedDown:
                break
            except (feed_mod.FeedPrivate, feed_mod.FeedRefused):
                self.log.info("изучено не отдано: отказ ленты")
                continue
            projects.mark_handed(root, meta["course"], int(meta["number"]))
            sent += 1
        return {"sent": sent, "left": len(projects.iter_unhanded(root)), "held": held}

    async def sync_pull(self) -> Dict[str, Any]:
        """Взять свежие данные хаба с GitHub — в начале урока (D-21); только перемотка, разошлись — стоп.

        После git — сводка хаба (D-63): предупреждения первой строкой ответа. Сбой ленты синхронизацию не ломает.
        """
        async def body(_ex: Any):
            result = await asyncio.to_thread(sync_mod.pull)
            try:
                reply = await asyncio.to_thread(feed_mod.summary)
            except feed_mod.FeedPrivate:
                result["feed_warnings"] = []
            except feed_mod.FeedDown as exc:
                result["feed_warnings"] = ["⚠ " + exc.message_ru]
            except feed_mod.FeedRefused:
                result["feed_warnings"] = []
            else:
                result["feed_warnings"] = list(reply.warnings)
                result["events"] = reply.data.get("events") or []
            return result

        return await self.run("sync_pull", body, google=False, retry_unavailable=False)

    async def sync_push(self) -> Dict[str, Any]:
        """Отправить данные хаба на GitHub — в конце урока (D-21); на GitHub новое — стоп, сначала sync_pull."""
        async def body(_ex: Any):
            result = await asyncio.to_thread(sync_mod.push)
            result["takes"] = self.flush_takes()
            result["studied"] = self.deliver_studied()
            return result

        return await self.run("sync_push", body, google=False, retry_unavailable=False,
                              budget_s=feed_mod.SYNC_BUDGET_S)

    async def outbox_flush(self) -> Dict[str, Any]:
        """Отправить конспекты из outbox; отправленный файл удаляется. Пусто — без обращения к Google."""
        try:
            files = outbox.pending()
        except LayerError as e:
            return e.to_response()
        if not files:
            return ok({"sent": 0, "left": 0, "notes": [], "waiting": []})

        async def body(ex: Executor):
            notes, waiting = [], []
            for path in outbox.pending():  # заново: при повторе уже отправленных файлов нет
                q = outbox.read(path)
                res = await self._save_note(ex, q.course, q.title, q.text)
                if res["status"] == NO_NOTEBOOK:  # D-51: ждёт блокнота курса, файл остаётся в очереди
                    waiting.append({"course": q.course, "title": q.title, "outbox_file": path.name,
                                    "message_ru": no_notebook_message(q.course)})
                    continue
                path.unlink()
                notes.append(res)
            return {"sent": len(notes), "left": len(outbox.pending()), "notes": notes, "waiting": waiting}

        return await self.run("outbox_flush", body)
