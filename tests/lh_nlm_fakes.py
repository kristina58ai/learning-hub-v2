"""Подменный исполнитель для тестов слоя команд: NotebookLM в памяти, без сети и без notebooklm-py.

Ошибки задаются словарём `fail`: имя метода → исключение (или список исключений — по одному на вызов).
Генерация идёт по шагам: каждый вызов `artifact_status` / `list_artifacts` двигает заказ на шаг к готовности.
"""
from __future__ import annotations

import itertools
import os
import tempfile
from typing import Any, Dict, List, Sequence

# Тесты не пишут в настоящую локальную папку слоя (журнал, выгрузка): своя временная.
os.environ["LH_LOCAL"] = tempfile.mkdtemp(prefix="lh-nlm-tests-")

from lh_nlm.executors.base import (ArtifactInfo, Executor, MindMapInfo, NoteInfo, NotebookInfo,
                                   SourceInfo)

_ids = itertools.count(1)


def _id(prefix: str) -> str:
    return f"{prefix}-{next(_ids)}"


class FakeExecutor(Executor):
    name = "fake"

    #: Как NotebookLM: при готовности артефакт получает своё название вместо нашего (T-12).
    DEFAULT_TITLES = {"quiz": "Экономика Тест", "flashcards": "Экономика Карточки"}

    def __init__(self, steps_to_ready: int = 2, language: str = "ru", overwrite_title: bool = True,
                 prompt_in_list: bool = True, courses: Sequence[str] = ()):
        """courses — у каких курсов блокнот «LH · <курс>» уже заведён (шаг «блокнот и источники», D-51)."""
        self.overwrite_title = overwrite_title
        self.prompt_in_list = prompt_in_list
        self.opened = False
        self.closed = False
        self.calls: List[str] = []
        self.fail: Dict[str, Any] = {}
        self.language = language
        self.remaining_percent = 90.0
        self.steps_to_ready = steps_to_ready
        self.notebooks: Dict[str, NotebookInfo] = {}
        self.sources: Dict[str, List[SourceInfo]] = {}
        self.notes: Dict[str, List[NoteInfo]] = {}
        self.artifacts: Dict[str, List[ArtifactInfo]] = {}
        self.progress: Dict[str, int] = {}
        self.mind_maps: Dict[str, List[MindMapInfo]] = {}
        self.refreshed = 0
        for course in courses:
            self.add_notebook(f"LH · {course}", sources=1)  # блокнот с источником — колоду есть из чего строить

    # --- служебное ---
    def _hit(self, method: str) -> None:
        self.calls.append(method)
        e = self.fail.get(method)
        if e is None:
            return
        if isinstance(e, list):
            if not e:
                return
            e = e.pop(0)
            if e is None:
                return
        raise e

    def _advance(self, nb: str) -> None:
        for a in self.artifacts.get(nb, []):
            if a.status in ("pending", "in_progress"):
                self.progress[a.id] = self.progress.get(a.id, 0) + 1
                a.status = "completed" if self.progress[a.id] >= self.steps_to_ready else "in_progress"
                if a.status == "completed" and self.overwrite_title:
                    a.title = self.DEFAULT_TITLES.get(a.kind, a.title)

    def add_notebook(self, title: str, sources: int = 0) -> NotebookInfo:
        nb = NotebookInfo(_id("nb"), title, sources)
        self.notebooks[nb.id] = nb
        self.sources[nb.id] = [SourceInfo(_id("src"), f"источник {i}") for i in range(sources)]
        return nb

    # --- интерфейс ---
    async def open(self) -> None:
        self._hit("open")
        self.opened = True

    async def close(self) -> None:
        self.closed = True

    async def account(self) -> Dict[str, Any]:
        self._hit("account")
        return {"language": self.language,
                "limit": {"remaining_percent": self.remaining_percent, "resets_at": "2026-11-17T20:00:00"}}

    async def ensure_language(self, code: str = "ru") -> str:
        self._hit("ensure_language")
        self.language = code
        return code

    async def list_notebooks(self) -> List[NotebookInfo]:
        self._hit("list_notebooks")
        for nb in self.notebooks.values():
            nb.sources_count = len(self.sources.get(nb.id, []))
        return list(self.notebooks.values())

    async def create_notebook(self, title: str) -> NotebookInfo:
        self._hit("create_notebook")
        return self.add_notebook(title)

    async def list_sources(self, notebook_id: str) -> List[SourceInfo]:
        self._hit("list_sources")
        return list(self.sources.get(notebook_id, []))

    async def add_source(self, notebook_id: str, target: str, is_file: bool) -> SourceInfo:
        self._hit("add_source")
        title = os.path.basename(target) if is_file else (target.rsplit("/", 1)[-1] or target)
        s = SourceInfo(_id("src"), title, None if is_file else target, "processing")
        self.sources.setdefault(notebook_id, []).append(s)
        return s

    async def list_notes(self, notebook_id: str) -> List[NoteInfo]:
        self._hit("list_notes")
        return list(self.notes.get(notebook_id, []))

    async def create_note(self, notebook_id: str, title: str, content: str) -> NoteInfo:
        self._hit("create_note")
        n = NoteInfo(_id("note"), title, content)
        self.notes.setdefault(notebook_id, []).append(n)
        return n

    async def list_artifacts(self, notebook_id: str, kind: str) -> List[ArtifactInfo]:
        self._hit("list_artifacts")
        self._advance(notebook_id)
        arts = [a for a in self.artifacts.get(notebook_id, []) if a.kind == kind]
        if not self.prompt_in_list:
            return [ArtifactInfo(a.id, a.title, a.kind, a.status, "") for a in arts]
        return arts

    async def generate(self, notebook_id: str, kind: str, instructions: str) -> ArtifactInfo:
        self._hit("generate")
        a = ArtifactInfo(_id("art"), f"Без названия ({kind})", kind, "pending", instructions)
        a.instructions = instructions  # type: ignore[attr-defined]
        self.artifacts.setdefault(notebook_id, []).append(a)
        return a

    async def artifact_status(self, notebook_id: str, artifact_id: str) -> str:
        self._hit("artifact_status")
        self._advance(notebook_id)
        for a in self.artifacts.get(notebook_id, []):
            if a.id == artifact_id:
                return a.status
        return "not_found"

    async def rename_artifact(self, notebook_id: str, artifact_id: str, title: str) -> None:
        self._hit("rename_artifact")
        for a in self.artifacts.get(notebook_id, []):
            if a.id == artifact_id:
                a.title = title

    async def download_artifact(self, notebook_id: str, artifact_id: str, kind: str) -> Any:
        self._hit("download_artifact")
        if kind == "quiz":
            return {"title": "тест", "questions": [{"question": "Что такое эластичность?", "answerOptions": []}]}
        return {"title": "карточки", "cards": [{"front": "вопрос", "back": "ответ"}]}

    async def list_mind_maps(self, notebook_id: str) -> List[MindMapInfo]:
        self._hit("list_mind_maps")
        return list(self.mind_maps.get(notebook_id, []))

    async def generate_mind_map(self, notebook_id: str, instructions: str, title: str,
                                language: str = "ru") -> MindMapInfo:
        self._hit("generate_mind_map")
        m = MindMapInfo(_id("mm"), "Майнд-карта", {"name": title, "children": [{"name": "идея"}]})
        self.mind_maps.setdefault(notebook_id, []).append(m)
        try:
            await self.rename_mind_map(notebook_id, m.id, title)
        except Exception:  # как исполнитель-библиотека: сбой переименования не бросается
            pass
        return MindMapInfo(m.id, m.title, m.tree)

    async def rename_mind_map(self, notebook_id: str, mind_map_id: str, title: str) -> None:
        self._hit("rename_mind_map")
        for m in self.mind_maps.get(notebook_id, []):
            if m.id == mind_map_id:
                m.title = title

    async def notebook_metadata(self, notebook_id: str) -> Dict[str, Any]:
        self._hit("notebook_metadata")
        nb = self.notebooks[notebook_id]
        return {"notebook": {"id": nb.id, "title": nb.title},
                "sources": [{"type": "url" if s.url else "file", "title": s.title, "url": s.url}
                            for s in self.sources.get(notebook_id, [])]}

    async def refresh_auth(self) -> Dict[str, Any]:
        self._hit("refresh_auth")
        self.refreshed += 1
        return {"refreshed": True}
