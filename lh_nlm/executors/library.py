"""Исполнитель-библиотека: notebooklm-py 0.8.6 (C4, ADR-003). Единственное место, где слой импортирует библиотеку.

- Вход — сохранённый профиль библиотеки (`%USERPROFILE%\\.notebooklm`, профиль `LH_NLM_PROFILE` или `default`).
- Свой повтор библиотеки выключен (AS §7.5): слой повторяет сам, один раз (`commands.Layer.run`).
- Исключения библиотеки переводятся в `LayerError` (vpn, login, limit, unavailable, library) — `translate`.
- Генерация не ждёт готовности: заказ возвращается сразу, готовность проверяет повторный вызов (D-27).
Карта API — заметка хаба `notes/notebooklm-py_api.md`.
"""
from __future__ import annotations

import json
import os
import tempfile
from contextlib import AsyncExitStack
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..health import GATE_MARKERS, classify
from ..response import LayerError
from .base import ArtifactInfo, Executor, MindMapInfo, NoteInfo, NotebookInfo, SourceInfo


def translate(exc: BaseException) -> LayerError:
    """Исключение библиотеки → вид ошибки слоя."""
    if isinstance(exc, LayerError):
        return exc
    from notebooklm.exceptions import (ArtifactDownloadError, ArtifactNotReadyError, AuthError, ClientError,
                                       NetworkError, RateLimitError)

    text = str(exc)
    detail = f"{type(exc).__name__}: {text}"[:500]
    if any(m in text for m in GATE_MARKERS):  # шлюз приходит обычным ValueError (T-07, T-09)
        return LayerError("vpn", detail=detail)
    if isinstance(exc, AuthError):
        return LayerError("login", detail=detail)
    if isinstance(exc, ClientError) and "permission denied" in text.lower():
        # Прерывистый отказ, пока в блокноте что-то собирается; повтор проходит (живой прогон 17.11, T-13).
        return LayerError("unavailable", "NotebookLM отклонил запрос (permission denied) — обычно проходит при "
                                         "повторе; если повторяется — проверь вход в Google", retry=True,
                          detail=detail)
    if isinstance(exc, (ArtifactDownloadError, ArtifactNotReadyError)):
        return LayerError("unavailable", "Материал собран, но содержимое ещё не отдаётся — повтори вызов",
                          retry=True, detail=detail)
    if isinstance(exc, RateLimitError):
        retry_after = getattr(exc, "retry_after", None)
        msg = "Лимит NotebookLM исчерпан" + (f" — повтор через {int(retry_after)} с" if retry_after else "") + \
              " — колода на вечер вчерашняя"
        return LayerError("limit", msg, detail=detail)
    if isinstance(exc, NetworkError):
        return LayerError("unavailable", detail=detail)
    return classify(exc)


def _translated(fn):
    @wraps(fn)
    async def wrapper(self, *args, **kwargs):
        try:
            return await fn(self, *args, **kwargs)
        except LayerError:
            raise
        except Exception as exc:  # noqa: BLE001 — всё превращается в вид ошибки
            raise translate(exc) from exc
    return wrapper


def _status(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


class LibraryExecutor(Executor):
    name = "library"

    def __init__(self, profile: Optional[str] = None):
        self.profile = profile or os.environ.get("LH_NLM_PROFILE") or "default"
        self._stack: Optional[AsyncExitStack] = None
        self.client: Any = None

    @property
    def c(self) -> Any:
        if self.client is None:
            raise LayerError("library", "Исполнитель не подключён (open не вызван)")
        return self.client

    @_translated
    async def open(self) -> None:
        from notebooklm import NotebookLMClient
        from notebooklm.options import ClientConfig, RetryOptions

        stack = AsyncExitStack()
        config = ClientConfig(retry=RetryOptions(rate_limit_max_retries=0, server_error_max_retries=0))
        try:
            self.client = await stack.enter_async_context(
                NotebookLMClient.from_storage(profile=self.profile, config=config))
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack

    async def close(self) -> None:
        stack, self._stack, self.client = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    @_translated
    async def account(self) -> Dict[str, Any]:
        language = await self.c.settings.get_output_language()
        limit = None
        try:
            usage = await self.c.settings.get_usage()
            windows = list(getattr(usage, "windows", ()) or ())
            if windows:
                w = min(windows, key=lambda x: x.remaining_percent)
                resets = getattr(w, "resets_at", None)
                limit = {"remaining_percent": round(float(w.remaining_percent), 2),
                         "resets_at": resets.isoformat() if resets is not None else None,
                         "window": _status(getattr(w, "kind", ""))}
        except Exception as exc:  # noqa: BLE001 — нет счётчика у аккаунта не мешает health
            e = translate(exc)
            if e.kind in ("vpn", "login", "unavailable"):
                raise e
        return {"language": language, "limit": limit}

    @_translated
    async def ensure_language(self, code: str = "ru") -> str:
        current = await self.c.settings.get_output_language()
        if current != code:
            await self.c.settings.set_output_language(code)
        return code

    @_translated
    async def list_notebooks(self) -> List[NotebookInfo]:
        return [NotebookInfo(nb.id, nb.title or "", int(getattr(nb, "sources_count", 0) or 0))
                for nb in await self.c.notebooks.list()]

    @_translated
    async def create_notebook(self, title: str) -> NotebookInfo:
        nb = await self.c.notebooks.create(title)
        return NotebookInfo(nb.id, nb.title or title, 0)

    @_translated
    async def list_sources(self, notebook_id: str) -> List[SourceInfo]:
        return [SourceInfo(s.id, s.title or "", getattr(s, "url", None), _status(getattr(s, "status", "")))
                for s in await self.c.sources.list(notebook_id)]

    @_translated
    async def add_source(self, notebook_id: str, target: str, is_file: bool) -> SourceInfo:
        if is_file:
            s = await self.c.sources.add_file(notebook_id, target, wait=False)
        else:
            s = await self.c.sources.add_url(notebook_id, target, wait=False)
        return SourceInfo(s.id, s.title or Path(target).name, getattr(s, "url", None),
                          _status(getattr(s, "status", "")) or "processing")

    @_translated
    async def list_notes(self, notebook_id: str) -> List[NoteInfo]:
        return [NoteInfo(n.id, n.title or "", n.content or "") for n in await self.c.notes.list(notebook_id)]

    @_translated
    async def create_note(self, notebook_id: str, title: str, content: str) -> NoteInfo:
        n = await self.c.notes.create(notebook_id, title=title, content=content)
        return NoteInfo(n.id, n.title or title, n.content or content)

    @staticmethod
    def _type(kind: str):
        from notebooklm import ArtifactType

        if kind == "quiz":
            return ArtifactType.QUIZ
        if kind == "flashcards":
            return ArtifactType.FLASHCARDS
        raise LayerError("library", f"Неизвестный вид материала: {kind}")

    @_translated
    async def list_artifacts(self, notebook_id: str, kind: str) -> List[ArtifactInfo]:
        arts = await self.c.artifacts.list(notebook_id, artifact_type=self._type(kind))
        return [ArtifactInfo(a.id, a.title or "", kind, a.status_str, getattr(a, "generation_prompt", None) or "")
                for a in arts]

    @_translated
    async def generate(self, notebook_id: str, kind: str, instructions: str) -> ArtifactInfo:
        from notebooklm import QuizQuantity

        self._type(kind)
        if kind == "quiz":
            g = await self.c.artifacts.generate_quiz(notebook_id, instructions=instructions,
                                                     quantity=QuizQuantity.FEWER)
        else:
            g = await self.c.artifacts.generate_flashcards(notebook_id, instructions=instructions,
                                                           quantity=QuizQuantity.FEWER)
        status = _status(g.status)
        if status == "failed":
            if getattr(g, "error_code", None) == "USER_DISPLAYABLE_ERROR":
                raise LayerError("limit", "NotebookLM не принял заказ: лимит генерации исчерпан — колода вчерашняя",
                                 detail=str(getattr(g, "error", "")))
            raise LayerError("library", "NotebookLM не принял заказ генерации — подробности в журнале слоя",
                             detail=str(getattr(g, "error", "")))
        return ArtifactInfo(g.task_id, "", kind, status or "pending", instructions)

    @_translated
    async def artifact_status(self, notebook_id: str, artifact_id: str) -> str:
        g = await self.c.artifacts.poll_status(notebook_id, artifact_id)
        return _status(g.status)

    @_translated
    async def rename_artifact(self, notebook_id: str, artifact_id: str, title: str) -> None:
        await self.c.artifacts.rename(notebook_id, artifact_id, title, return_object=False)

    @_translated
    async def download_artifact(self, notebook_id: str, artifact_id: str, kind: str) -> Any:
        self._type(kind)
        fd, path = tempfile.mkstemp(prefix="lh-nlm-", suffix=".json")
        os.close(fd)
        try:
            if kind == "quiz":
                await self.c.artifacts.download_quiz(notebook_id, path, artifact_id=artifact_id, output_format="json")
            else:
                await self.c.artifacts.download_flashcards(notebook_id, path, artifact_id=artifact_id,
                                                           output_format="json")
            return json.loads(Path(path).read_text(encoding="utf-8"))
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    @_translated
    async def list_mind_maps(self, notebook_id: str) -> List[MindMapInfo]:
        return [MindMapInfo(m.id, m.title or "", m.tree if isinstance(m.tree, dict) else {})
                for m in await self.c.mind_maps.list(notebook_id)]

    @_translated
    async def generate_mind_map(self, notebook_id: str, instructions: str, title: str,
                                language: str = "ru") -> MindMapInfo:
        from notebooklm import MindMapKind

        res = await self.c.artifacts.generate_mind_map(notebook_id, language=language, instructions=instructions)
        tree = res.mind_map if isinstance(res.mind_map, dict) else {}
        named = ""
        if res.note_id:
            try:
                await self.c.mind_maps.rename(notebook_id, res.note_id, title, kind=MindMapKind.NOTE_BACKED,
                                              return_object=False)
                named = title
            except Exception:  # noqa: BLE001 — карта есть; не бросаем, иначе повтор команды сделает вторую
                named = ""
        return MindMapInfo(res.note_id or "", named, tree)

    @_translated
    async def rename_mind_map(self, notebook_id: str, mind_map_id: str, title: str) -> None:
        await self.c.mind_maps.rename(notebook_id, mind_map_id, title, return_object=False)

    @_translated
    async def notebook_metadata(self, notebook_id: str) -> Dict[str, Any]:
        md = await self.c.notebooks.get_metadata(notebook_id)
        sources = []
        for s in getattr(md, "sources", []) or []:
            sources.append({"type": _status(getattr(s, "kind", None) or getattr(s, "type", None) or ""),
                            "title": getattr(s, "title", "") or "", "url": getattr(s, "url", None)})
        return {"notebook": {"id": md.id, "title": md.title,
                             "created_at": md.created_at.isoformat() if md.created_at else None},
                "sources": sources}

    @_translated
    async def refresh_auth(self) -> Dict[str, Any]:
        await self.c.refresh_auth()
        return {"refreshed": True}
