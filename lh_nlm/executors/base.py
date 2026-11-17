"""Интерфейс исполнителя (C4, ADR-003): всё, что слою нужно от NotebookLM.

Сейчас — `LibraryExecutor` (notebooklm-py); позже на это же место встаёт браузерный исполнитель (Q-01).
Методы асинхронные; ошибки связи исполнитель отдаёт как `LayerError` нужного вида (vpn, login, limit,
unavailable, library) — слой выше библиотеку не знает (AS §14).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

ARTIFACT_KINDS = ("quiz", "flashcards")
#: Состояния генерации: pending, in_progress, completed, failed, not_found, scheduled, removed.
DONE, FAILED = "completed", "failed"
IN_PROGRESS = ("pending", "in_progress", "scheduled")


@dataclass
class NotebookInfo:
    id: str
    title: str
    sources_count: int = 0


@dataclass
class SourceInfo:
    id: str
    title: str
    url: Optional[str] = None
    status: str = ""


@dataclass
class NoteInfo:
    id: str
    title: str
    content: str = ""


@dataclass
class ArtifactInfo:
    id: str
    title: str
    kind: str
    status: str
    #: Текст заказа (instructions), с которым артефакт сгенерирован; по метке в нём слой узнаёт свой заказ —
    #: название NotebookLM переписывает при готовности (T-12).
    prompt: str = ""


@dataclass
class MindMapInfo:
    id: str
    title: str
    tree: Dict[str, Any] = field(default_factory=dict)


class Executor(ABC):
    """Исполнитель команд NotebookLM. Один экземпляр живёт, пока работает сервер или одна команда CLI."""

    name = "base"

    @abstractmethod
    async def open(self) -> None:
        """Подключиться (вход, токены). Именно здесь ловятся региональный шлюз и протухший вход."""

    @abstractmethod
    async def close(self) -> None:
        """Отключиться; обновлённые куки сохраняются."""

    @abstractmethod
    async def account(self) -> Dict[str, Any]:
        """Сведения для health: язык вывода, остаток лимита ({remaining_percent, resets_at} или None)."""

    @abstractmethod
    async def ensure_language(self, code: str = "ru") -> str:
        """Язык вывода аккаунта (T-04): поставить, если другой; вернуть действующий."""

    @abstractmethod
    async def list_notebooks(self) -> List[NotebookInfo]: ...

    @abstractmethod
    async def create_notebook(self, title: str) -> NotebookInfo: ...

    @abstractmethod
    async def list_sources(self, notebook_id: str) -> List[SourceInfo]: ...

    @abstractmethod
    async def add_source(self, notebook_id: str, target: str, is_file: bool) -> SourceInfo:
        """Ссылка или файл; без ожидания обработки."""

    @abstractmethod
    async def list_notes(self, notebook_id: str) -> List[NoteInfo]: ...

    @abstractmethod
    async def create_note(self, notebook_id: str, title: str, content: str) -> NoteInfo: ...

    @abstractmethod
    async def list_artifacts(self, notebook_id: str, kind: str) -> List[ArtifactInfo]: ...

    @abstractmethod
    async def generate(self, notebook_id: str, kind: str, instructions: str) -> ArtifactInfo:
        """Заказать тест или карточки; возвращается сразу (статус pending), без ожидания."""

    @abstractmethod
    async def artifact_status(self, notebook_id: str, artifact_id: str) -> str: ...

    @abstractmethod
    async def rename_artifact(self, notebook_id: str, artifact_id: str, title: str) -> None: ...

    @abstractmethod
    async def download_artifact(self, notebook_id: str, artifact_id: str, kind: str) -> Any:
        """Содержимое готового теста или карточек (разобранный JSON)."""

    @abstractmethod
    async def list_mind_maps(self, notebook_id: str) -> List[MindMapInfo]: ...

    @abstractmethod
    async def generate_mind_map(self, notebook_id: str, instructions: str, title: str,
                                language: str = "ru") -> MindMapInfo:
        """Майнд-карта собирается сразу (синхронно); название title — если переименование прошло, иначе прежнее.
        Сбой переименования не бросается: карта уже создана, повтор команды не должен делать вторую."""

    @abstractmethod
    async def rename_mind_map(self, notebook_id: str, mind_map_id: str, title: str) -> None: ...

    @abstractmethod
    async def notebook_metadata(self, notebook_id: str) -> Dict[str, Any]:
        """Блокнот и список источников (тип, название, ссылка) — для выгрузки."""

    @abstractmethod
    async def refresh_auth(self) -> Dict[str, Any]:
        """Продлить вход (RotateCookies) и сохранить куки."""
