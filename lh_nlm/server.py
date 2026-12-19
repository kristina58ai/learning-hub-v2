"""MCP-сервер слоя команд (stdio, официальный SDK 2.x — `MCPServer`, T-10). Запускает приложение Claude:

    python -m lh_nlm.server

Инструменты слоя и ленты; ответ каждого — единый `{ok, data}` / `{ok:false, error}`.
Одно подключение к NotebookLM живёт, пока жив сервер; stdout занят протоколом — журнал только в файл.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer

from .commands import Layer
from .config import get_logger, quiet_libraries

INSTRUCTIONS = (
    "Слой команд Learning-hub к NotebookLM — единственная дверь в Google. Ответ любой команды: "
    "{ok: true, data} или {ok: false, error: {kind, message_ru, retry}}; kind — vpn, login, limit, unavailable, "
    "library, sync. message_ru показывай оператору как есть. materials и deck: первый вызов заказывает и сразу "
    "отвечает (status ordered), тот же вызов позже — in_progress или ready; не жди дольше одного вызова. "
    "conspect_save при недоступности NotebookLM кладёт конспект в очередь (status queued) — урок продолжается. "
    "Блокнот курса заводят только notebook_ensure и source_add: у курса без блокнота или с блокнотом без источников materials и deck отвечают "
    "status no_notebook (ничего не заказано), conspect_save кладёт конспект в очередь. "
    "Удалять блокноты и источники слой не умеет."
)


def build(layer: Optional[Layer] = None) -> MCPServer:
    layer = layer or Layer()

    @asynccontextmanager
    async def lifespan(_server):
        try:
            yield {}
        finally:
            await layer.close()

    server = MCPServer(name="lh-nlm", instructions=INSTRUCTIONS, lifespan=lifespan)

    @server.tool(description="Проверка: VPN, вход в Google, остаток лимита NotebookLM, язык вывода.")
    async def health() -> Dict[str, Any]:
        return await layer.health()

    @server.tool(description="Найти или создать блокнот курса «LH · <курс>»; вернуть его номер и число источников.")
    async def notebook_ensure(course: str) -> Dict[str, Any]:
        return await layer.notebook_ensure(course)

    @server.tool(description="Добавить одобренный оператором источник (ссылка http(s) или путь к файлу) в блокнот "
                             "курса. С 45 источников — предупреждение, на 50 — отказ.")
    async def source_add(course: str, target: str) -> Dict[str, Any]:
        return await layer.source_add(course, target)

    @server.tool(description="Конспект урока заметкой «<тема> · ГГГГ-ММ-ДД» в блокнот курса, без дубля. "
                             "NotebookLM недоступен или блокнота курса ещё нет — в очередь (status queued). "
                             "day — ГГГГ-ММ-ДД, по умолчанию сегодня.")
    async def conspect_save(course: str, topic: str, text: str, day: Optional[str] = None) -> Dict[str, Any]:
        return await layer.conspect_save(course, topic, text, day)

    @server.tool(description="Материалы урока по теме: тест и майнд-карта, на русском. Первый вызов заказывает, "
                             "повторный — статус или готовое содержимое. Блокнота курса нет или в нём нет источников — status no_notebook.")
    async def materials(course: str, topic: str) -> Dict[str, Any]:
        return await layer.materials(course, topic)

    @server.tool(description="Колоды «<курс> ГГГГ-ММ-ДД» по курсам с темами со сроком. due — список "
                             "[{course, topics: [...]}] (из lh due); не передан — слой спросит lh due сам. "
                             "Повторный вызов за дату — статус, не второй заказ. Курс без блокнота или без источников — "
                             "status no_notebook, колода не заказывается.")
    async def deck(day: Optional[str] = None, due: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        return await layer.deck(day, due=due)

    @server.tool(description="Отправить конспекты из очереди (после возврата доступа к NotebookLM); конспекты "
                             "курсов без блокнота остаются в очереди (waiting).")
    async def outbox_flush() -> Dict[str, Any]:
        return await layer.outbox_flush()

    @server.tool(description="Выгрузить блокнот курса (заметки, источники) в локальную папку для ручного хранения.")
    async def export(course: str) -> Dict[str, Any]:
        return await layer.export(course)

    @server.tool(description="Сводка ленты Горнила по подписке learning-hub: события и предупреждения. "
                             "Это и отметка входа хаба.")
    async def feed_summary() -> Dict[str, Any]:
        return await layer.feed_summary()


    @server.tool(description="Прочитать общие утверждённые факты для подбора материала и занятий.")
    async def feed_knowledge(identifier: str = "", project: str = "", topic: str = "") -> Dict[str, Any]:
        return await layer.feed_knowledge(identifier, project, topic)

    @server.tool(description="Отправить предложение по просьбе оператора. Карточка с id, value, source, verified_on. "
                             "Утверждение проходит в Горниле после отправки.")
    async def knowledge_submit(card: Dict[str, Any]) -> Dict[str, Any]:
        return await layer.knowledge_submit(card)

    @server.tool(description="Отметить событие ленты как взятое в задание. Ставит только Учитель после "
                             "использования в уроке. Лента недоступна — отметка в очереди (status queued).")
    async def feed_take(event: str) -> Dict[str, Any]:
        return await layer.feed_take(event)

    @server.tool(description="Отменить отметку «взято». Если она ещё в очереди — очередь очищается, лента не зовётся.")
    async def feed_untake(event: str) -> Dict[str, Any]:
        return await layer.feed_untake(event)

    @server.tool(description="Запись календаря: срок итогового проекта (kind=срок) или отложенный тест (kind=тест). "
                             "Один пункт на курс, дату и вид. В Google задачу ставит чат после «да» оператора.")
    async def feed_calendar(course: str, kind: str, day: str, title: str, link: str = "") -> Dict[str, Any]:
        return await layer.feed_calendar(course, kind, day, title, link)

    @server.tool(description="Взять свежие данные хаба с GitHub (начало урока): только перемотка, разошлись — стоп.")
    async def sync_pull() -> Dict[str, Any]:
        return await layer.sync_pull()

    @server.tool(description="Отправить данные хаба на GitHub (конец урока): на GitHub новое — стоп, сначала sync_pull.")
    async def sync_push() -> Dict[str, Any]:
        return await layer.sync_push()

    @server.tool(description="Продлить вход в Google (обычно раз в день по расписанию).")
    async def auth_refresh() -> Dict[str, Any]:
        return await layer.auth_refresh()

    return server


def main() -> None:
    quiet_libraries()
    get_logger().info("сервер lh-nlm: старт (stdio)")
    build().run("stdio")


if __name__ == "__main__":
    main()
