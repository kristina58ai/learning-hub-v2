"""Единый ответ слоя команд (AS §7.2–7.3, D-30).

`{ok: true, data: …}` или `{ok: false, error: {kind, message_ru, retry}}`.
Виды ошибок: vpn, login, limit, unavailable, library — сбои связи с Google; sync — git-синхронизация данных.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

KINDS = ("vpn", "login", "limit", "unavailable", "library", "sync")

#: Текст для оператора по умолчанию и признак «повтор имеет смысл».
DEFAULTS: Dict[str, tuple] = {
    "vpn": ("Google не пускает текущий выход: включи VPN или смени сервер VPN и повтори", True),
    "login": ("Вход в Google просрочен: обнови вход — lh-nlm auth_refresh (или войди заново через Firefox)", False),
    "limit": ("Лимит NotebookLM исчерпан — колода на вечер вчерашняя", False),
    "unavailable": ("NotebookLM недоступен — урок идёт без его материалов", True),
    "library": ("Сбой библиотеки NotebookLM — подробности в журнале слоя", False),
    "sync": ("Синхронизация данных остановлена — подробности в сообщении", False),
}


class LayerError(Exception):
    """Ошибка слоя с видом из KINDS; превращается в ответ `{ok: false, error: …}`."""

    def __init__(self, kind: str, message_ru: Optional[str] = None, retry: Optional[bool] = None,
                 detail: Optional[str] = None):
        if kind not in KINDS:
            raise ValueError(f"неизвестный вид ошибки: {kind}")
        default_message, default_retry = DEFAULTS[kind]
        self.kind = kind
        self.message_ru = message_ru or default_message
        self.retry = default_retry if retry is None else retry
        self.detail = detail
        super().__init__(f"{kind}: {self.message_ru}" + (f" ({detail})" if detail else ""))

    def to_response(self) -> Dict[str, Any]:
        return err(self.kind, self.message_ru, self.retry)


def ok(data: Any = None) -> Dict[str, Any]:
    return {"ok": True, "data": data}


def err(kind: str, message_ru: Optional[str] = None, retry: Optional[bool] = None) -> Dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"неизвестный вид ошибки: {kind}")
    default_message, default_retry = DEFAULTS[kind]
    return {"ok": False, "error": {"kind": kind, "message_ru": message_ru or default_message,
                                   "retry": default_retry if retry is None else bool(retry)}}


def is_valid(response: Any) -> bool:
    """Проверка формы ответа — для тестов и для сервера перед отдачей."""
    if not isinstance(response, dict) or set(response) - {"ok", "data", "error"}:
        return False
    if response.get("ok") is True:
        return "error" not in response
    if response.get("ok") is False:
        e = response.get("error")
        return (isinstance(e, dict) and e.get("kind") in KINDS and isinstance(e.get("message_ru"), str)
                and isinstance(e.get("retry"), bool) and "data" not in response)
    return False
