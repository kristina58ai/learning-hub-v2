"""Настройки слоя: пути данных, локальная папка, журнал (AS §11, §12.4).

- `LH_DATA` — папка репозитория состояния хаба (outbox, синхронизация). Без неё команды, которым нужны данные,
  отвечают ошибкой с подсказкой; Google-команды работают и без неё.
- Локальная папка — `%LOCALAPPDATA%\\Learning-hub` (журнал, выгрузка, заказы); переопределяется `LH_LOCAL`.
- Журнал — `<локальная>\\logs\\lh-nlm.log`, ротация по размеру. В stdout ничего не пишется: stdio занят MCP.
"""
from __future__ import annotations

import logging
import os
import socket
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from .response import LayerError

LOG_NAME = "lh_nlm"
COMMAND_BUDGET_S = 60.0  # запас до 80 с, которые Cowork ждёт ответа (F-04)
NOTEBOOK_PREFIX = "LH · "
SOURCE_WARN_FROM = 45
SOURCE_LIMIT = 50


def local_dir() -> Path:
    base = os.environ.get("LH_LOCAL")
    if base:
        return Path(base)
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / "Learning-hub"


def data_dir(required: bool = True) -> Optional[Path]:
    """Папка репозитория данных из `LH_DATA`; required — ошибка, если не задана или её нет."""
    value = os.environ.get("LH_DATA")
    if not value:
        if required:
            raise LayerError("library", "Не задана папка данных хаба: переменная LH_DATA (её ставит установка машины)")
        return None
    path = Path(value)
    if required and not path.is_dir():
        raise LayerError("library", f"Папка данных хаба не найдена: {path}")
    return path


def machine_name() -> str:
    """Имя машины для коммитов синхронизации: файл `.machine` в данных (AS §12.4), иначе имя компьютера."""
    d = data_dir(required=False)
    if d is not None:
        f = d / ".machine"
        if f.is_file():
            name = f.read_text(encoding="utf-8").strip()
            if name:
                return name
    return (os.environ.get("COMPUTERNAME") or socket.gethostname() or "unknown").lower()


def notebook_title(course: str) -> str:
    course = (course or "").strip()
    if not course:
        raise LayerError("library", "Не указан курс")
    return NOTEBOOK_PREFIX + course


def quiet_libraries() -> None:
    """Библиотека и httpx пишут в stderr каждый запрос (INFO) — в сервере и CLI оставляем только предупреждения."""
    for name in ("httpx", "httpcore", "notebooklm"):
        logging.getLogger(name).setLevel(logging.WARNING)


_configured = False


def get_logger() -> logging.Logger:
    """Журнал слоя в файл с ротацией; при недоступной папке — молча без файла (stdout не трогаем)."""
    global _configured
    logger = logging.getLogger(LOG_NAME)
    if not _configured:
        _configured = True
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            log_dir = local_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(log_dir / "lh-nlm.log", maxBytes=1_000_000, backupCount=3,
                                          encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
        except OSError:
            logger.addHandler(logging.NullHandler())
    return logger
