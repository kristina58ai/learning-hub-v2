"""lh-nlm — слой команд Learning-hub к NotebookLM.

Единственная точка входа в Google (AS §3.3, ADR-003): MCP-сервер для приложения Claude
(`python -m lh_nlm.server`) и те же команды из командной строки (`python -m lh_nlm <команда>`).
Ответ любой команды — `{ok: true, data}` или `{ok: false, error: {kind, message_ru, retry}}` (AS §7.2).
"""

__version__ = "0.1.0"
