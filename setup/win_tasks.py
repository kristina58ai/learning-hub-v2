"""Задания Планировщика Windows (AS §3.1 C5; D-40): продление входа в Google; позже — колоды и материалы в 21:00.

    py -3.12 setup\\win_tasks.py xml auth-refresh [--hourly] [--out ФАЙЛ]   показать XML задания (ничего не ставит)
    py -3.12 setup\\win_tasks.py install auth-refresh [--hourly]           поставить или обновить задание
    py -3.12 setup\\win_tasks.py status [auth-refresh]                     последний запуск, результат, следующий запуск
    py -3.12 setup\\win_tasks.py run auth-refresh                          запустить сейчас
    py -3.12 setup\\win_tasks.py remove auth-refresh                       откат: снять задание
    py -3.12 setup\\win_tasks.py vpn-events [--count N]                    последние подключения сетей (имя сети туннеля)

«Продление входа» (`\\Learning-hub\\auth-refresh`): каждый день в 20:45 (перед колодами в 21:00); пропущенный запуск —
при первой возможности; и при подключении VPN — событие 10000 журнала NetworkProfile для сети туннеля
(`happ-default-tun`, F-11) через минуту. Работает от батареи, без окна (`pythonw.exe -m lh_nlm auth_refresh`), только
когда пользователь вошёл в Windows. Код берётся из основной папки кода — файлы этой ветки заданию не нужны.
Без VPN попытка пишется в журнал слоя видом vpn, следующая пройдёт при подключении VPN. `--hourly` — запасной
повтор раз в час, если событие VPN не сработает.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

from setup_common import (Runner, SetupError, ansi_encoding, code_root, lh_local_default, main_wrapper, oem_encoding,
                          refuse_in_app, run, say)

TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
FOLDER = "\\Learning-hub\\"
NETWORK_LOG = "Microsoft-Windows-NetworkProfile/Operational"
VPN_NETWORK = "happ-default-tun"
RESULT_WORDS = {0: "ок", 1: "ошибка — вид и текст в журнале", 2: "неверный вызов команды",
                267009: "идёт сейчас", 267011: "ещё не запускалось"}

TASKS: Dict[str, Dict[str, object]] = {
    "auth-refresh": {
        "description": "Learning-hub: продление входа в Google (lh_nlm auth_refresh) — ежедневно 20:45, пропущенное — "
                       "при первой возможности, и при подключении VPN (D-40)",
        "arguments": "-m lh_nlm auth_refresh",
        "time": "20:45",
        "vpn_trigger": True,
        "time_limit": "PT5M",
        "log": "lh-nlm.log",
    },
    "evening": {
        "description": "Learning-hub: колоды на сегодня и материалы следующего учебного дня (setup\\evening.py) — "
                       "ежедневно 21:00, пропущенное — при первой возможности (AS §8.1 шаг 7, D-18)",
        "arguments": '"{root}\\setup\\evening.py" --data "{data}"',
        "time": "21:00",
        "vpn_trigger": False,
        "time_limit": "PT30M",
        "needs_data": True,
        "log": "evening.log",
    },
}


def task_path(name: str) -> str:
    if name not in TASKS:
        raise SetupError(f"нет такого задания: {name} (есть: {', '.join(TASKS)})")
    return FOLDER + name


def vpn_subscription(network: str) -> str:
    """Запрос событий: сеть с этим именем подключена (NetworkProfile 10000)."""
    if not re.fullmatch(r"[A-Za-z0-9 ._()\-]{1,80}", network):
        raise SetupError(f"имя сети «{network}» — только латиница, цифры, пробел и . _ ( ) -")
    select = (f"*[System[Provider[@Name='Microsoft-Windows-NetworkProfile'] and EventID=10000]] "
              f"and *[EventData[Data[@Name='Name']='{network}']]")
    return (f'<QueryList><Query Id="0" Path="{NETWORK_LOG}"><Select Path="{NETWORK_LOG}">{select}</Select>'
            f'</Query></QueryList>')


def _sub(parent: ET.Element, tag: str, text: Optional[str] = None) -> ET.Element:
    el = ET.SubElement(parent, f"{{{TASK_NS}}}{tag}")
    if text is not None:
        el.text = text
    return el


def task_arguments(name: str, root: Path, data: Optional[Path] = None) -> str:
    spec = TASKS[name]
    if spec.get("needs_data") and data is None:
        raise SetupError(f"заданию {name} нужна папка данных: --data C:\\Coding\\Learning-hub-data")
    return str(spec["arguments"]).format(root=str(Path(root)), data=str(Path(data)) if data else "")


def build_task_xml(name: str, root: Path, sid: str, start_day: dt.date, network: str = VPN_NETWORK,
                   hourly: bool = False, data: Optional[Path] = None) -> str:
    """XML задания Планировщика (схема 1.2). Порядок элементов триггеров — как требует схема."""
    task_path(name)
    spec = TASKS[name]
    arguments = task_arguments(name, root, data)
    ET.register_namespace("", TASK_NS)
    task = ET.Element(f"{{{TASK_NS}}}Task", {"version": "1.2"})
    info = _sub(task, "RegistrationInfo")
    _sub(info, "Author", "Learning-hub setup")
    _sub(info, "Description", spec["description"])
    _sub(info, "URI", task_path(name))

    triggers = _sub(task, "Triggers")
    cal = _sub(triggers, "CalendarTrigger")
    if hourly:
        rep = _sub(cal, "Repetition")
        _sub(rep, "Interval", "PT1H")
        _sub(rep, "Duration", "P1D")
        _sub(rep, "StopAtDurationEnd", "false")
    _sub(cal, "StartBoundary", f"{start_day.isoformat()}T{spec['time']}:00")
    _sub(cal, "Enabled", "true")
    by_day = _sub(cal, "ScheduleByDay")
    _sub(by_day, "DaysInterval", "1")
    if spec.get("vpn_trigger"):
        ev = _sub(triggers, "EventTrigger")
        _sub(ev, "Enabled", "true")
        _sub(ev, "Subscription", vpn_subscription(network))
        _sub(ev, "Delay", "PT1M")

    principal = _sub(_sub(task, "Principals"), "Principal")
    principal.set("id", "Author")
    _sub(principal, "UserId", sid)
    _sub(principal, "LogonType", "InteractiveToken")
    _sub(principal, "RunLevel", "LeastPrivilege")

    st = _sub(task, "Settings")
    for tag, value in (("MultipleInstancesPolicy", "IgnoreNew"), ("DisallowStartIfOnBatteries", "false"),
                       ("StopIfGoingOnBatteries", "false"), ("AllowHardTerminate", "true"),
                       ("StartWhenAvailable", "true"), ("RunOnlyIfNetworkAvailable", "false")):
        _sub(st, tag, value)
    idle = _sub(st, "IdleSettings")
    _sub(idle, "StopOnIdleEnd", "false")
    _sub(idle, "RestartOnIdle", "false")
    for tag, value in (("AllowStartOnDemand", "true"), ("Enabled", "true"), ("Hidden", "false"),
                       ("RunOnlyIfIdle", "false"), ("WakeToRun", "false"),
                       ("ExecutionTimeLimit", str(spec["time_limit"])), ("Priority", "7")):
        _sub(st, tag, value)

    actions = _sub(task, "Actions")
    actions.set("Context", "Author")
    exe = _sub(actions, "Exec")
    _sub(exe, "Command", str(Path(root) / ".venv" / "Scripts" / "pythonw.exe"))
    _sub(exe, "Arguments", arguments)
    _sub(exe, "WorkingDirectory", str(Path(root)))
    return '<?xml version="1.0" encoding="UTF-16"?>\n' + ET.tostring(task, encoding="unicode")


def write_task_xml(text: str, path: Path) -> Path:
    """Файл для schtasks: UTF-16 с BOM, как ждёт Планировщик."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-16")
    return path


def parse_sid(whoami_csv: str) -> str:
    m = re.search(r"S-1-5-[0-9-]+", whoami_csv or "")
    if not m:
        raise SetupError("не удалось узнать SID пользователя (whoami /user)")
    return m.group(0)


def current_sid(runner: Runner = run) -> str:
    return parse_sid(runner(["whoami", "/user", "/fo", "csv", "/nh"]).stdout or "")


def schtasks_create(name: str, xml_file: Path) -> List[str]:
    return ["schtasks", "/create", "/tn", task_path(name), "/xml", str(xml_file), "/f"]


def schtasks_run(name: str) -> List[str]:
    return ["schtasks", "/run", "/tn", task_path(name)]


def schtasks_delete(name: str) -> List[str]:
    return ["schtasks", "/delete", "/tn", task_path(name), "/f"]


def status_command(name: str) -> List[str]:
    """Состояние задания через PowerShell — поля не зависят от языка Windows (у schtasks /query они русские)."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              f"$i=Get-ScheduledTaskInfo -TaskPath '{FOLDER}' -TaskName '{name}' -ErrorAction Stop; "
              "$t=Get-ScheduledTask -TaskPath '" + FOLDER + "' -TaskName '" + name + "'; "
              "[pscustomobject]@{state=[string]$t.State; last_run=[string]$i.LastRunTime; "
              "last_result=$i.LastTaskResult; next_run=[string]$i.NextRunTime; missed=$i.NumberOfMissedRuns} "
              "| ConvertTo-Json -Compress")
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]


def parse_network_events(xml_text: str) -> List[Dict[str, str]]:
    """События wevtutil /f:xml (без общего корня) → [{time, event, name}] от новых к старым."""
    body = re.sub(r"<\?xml[^>]*\?>", "", xml_text or "")
    try:
        root = ET.fromstring(f"<Events>{body}</Events>")
    except ET.ParseError as e:
        raise SetupError(f"не разобран вывод wevtutil: {e}")
    ns = "{http://schemas.microsoft.com/win/2004/08/events/event}"
    out = []
    for e in root.iter(f"{ns}Event"):
        eid = e.findtext(f"{ns}System/{ns}EventID") or ""
        t = e.find(f"{ns}System/{ns}TimeCreated")
        name = ""
        for d in e.iter(f"{ns}Data"):
            if d.get("Name") == "Name":
                name = d.text or ""
        out.append({"time": t.get("SystemTime", "") if t is not None else "",
                    "event": {"10000": "подключена", "10001": "отключена"}.get(eid, eid), "name": name})
    return out


def _local_copy(name: str) -> Path:
    return lh_local_default() / "setup" / f"task-{name}.xml"


def install(name: str, hourly: bool, runner: Runner = run, root: Optional[Path] = None,
            today: Optional[dt.date] = None, network: str = VPN_NETWORK, data: Optional[Path] = None) -> List[str]:
    task_path(name)
    root = root or code_root()
    pyw = Path(root) / ".venv" / "Scripts" / "pythonw.exe"
    if not pyw.is_file():
        raise SetupError(f"нет окружения слоя ({pyw}) — сначала `layer_venv.py create`")
    notes: List[str] = []
    if TASKS[name].get("needs_data"):
        if data is None or not (Path(data) / ".machine").is_file():
            raise SetupError(f"заданию {name} нужна подготовленная папка данных (--data, с .machine — lh init)")
        if not (Path(root) / "setup" / "evening.py").is_file():
            notes.append(f"внимание: в {root} ещё нет setup\\evening.py — задание заработает, когда ветка "
                         "«Роли и установка» вольётся в main и основная папка кода подтянется")
    xml_file = write_task_xml(build_task_xml(name, Path(root), current_sid(runner), today or dt.date.today(),
                                             network, hourly, data), _local_copy(name))
    r = runner(schtasks_create(name, xml_file), encoding=oem_encoding())
    if r.returncode != 0:
        raise SetupError(f"schtasks /create не прошёл (код {r.returncode}): {(r.stderr or r.stdout or '').strip()}")
    trig = "триггеры: ежедневно " + str(TASKS[name]["time"]) + (" + раз в час" if hourly else "") + \
        ", пропущенный — при первой возможности"
    if TASKS[name].get("vpn_trigger"):
        trig += f", подключение сети «{network}» + 1 мин"
    return [f"задание поставлено: {task_path(name)}", f"копия XML: {xml_file}", trig] + notes


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="win_tasks", description="Задания Планировщика Windows для Learning-hub")
    p.add_argument("--code-root", help="папка кода (по умолчанию — основная папка репозитория)")
    p.add_argument("--vpn-network", default=VPN_NETWORK, help="имя сети туннеля VPN (vpn-events покажет)")
    sub = p.add_subparsers(dest="command", required=True, metavar="команда")
    s = sub.add_parser("xml")
    s.add_argument("name")
    s.add_argument("--hourly", action="store_true")
    s.add_argument("--data", help="папка данных (для задания evening)")
    s.add_argument("--out")
    s = sub.add_parser("install")
    s.add_argument("name")
    s.add_argument("--hourly", action="store_true")
    s.add_argument("--data", help="папка данных (для задания evening)")
    s = sub.add_parser("status")
    s.add_argument("name", nargs="?", default="auth-refresh")
    for cmd in ("run", "remove"):
        s = sub.add_parser(cmd)
        s.add_argument("name")
    s = sub.add_parser("vpn-events")
    s.add_argument("--count", type=int, default=20)
    return p


def _main(argv: List[str]) -> int:
    a = _parser().parse_args(argv)
    root = Path(a.code_root) if a.code_root else code_root()
    if a.command == "xml":
        text = build_task_xml(a.name, root, current_sid(), dt.date.today(), a.vpn_network, a.hourly,
                              Path(a.data) if a.data else None)
        if a.out:
            say(f"записано: {write_task_xml(text, Path(a.out))}")
        else:
            say(text)
        return 0
    if a.command == "vpn-events":
        r = run(["wevtutil", "qe", NETWORK_LOG, "/q:*[System[(EventID=10000 or EventID=10001)]]",
                 f"/c:{a.count}", "/rd:true", "/f:xml"], encoding=ansi_encoding())
        if r.returncode != 0:
            raise SetupError(f"wevtutil не прошёл: {(r.stderr or '').strip()}")
        for e in parse_network_events(r.stdout or ""):
            say(f"{e['time'][:19].replace('T', ' ')} UTC  {e['event']:<10}  {e['name']}")
        return 0
    if a.command == "status":
        task_path(a.name)
        r = run(status_command(a.name))
        if r.returncode != 0:
            say(f"задания {task_path(a.name)} нет или оно недоступно")
            return 1
        info = json.loads((r.stdout or "{}").strip() or "{}")
        result = info.get("last_result")
        say(f"задание {task_path(a.name)}: {info.get('state')}",
            f"последний запуск: {info.get('last_run')} · результат: {result} ({RESULT_WORDS.get(result, 'см. журнал слоя')})",
            f"следующий запуск: {info.get('next_run')} · пропущено запусков: {info.get('missed')}",
            f"итог — в журнале {lh_local_default() / 'logs' / str(TASKS[a.name]['log'])}")
        return 0
    refuse_in_app()
    if a.command == "install":
        say(*install(a.name, a.hourly, root=root, network=a.vpn_network, data=Path(a.data) if a.data else None))
        return 0
    if a.command == "run":
        r = run(schtasks_run(a.name), encoding=oem_encoding())
        if r.returncode != 0:
            raise SetupError(f"schtasks /run не прошёл: {(r.stderr or r.stdout or '').strip()}")
        say(f"запущено: {task_path(a.name)} — итог через ~15 с: `win_tasks.py status {a.name}` и журнал слоя")
        return 0
    if a.command == "remove":
        r = run(schtasks_delete(a.name), encoding=oem_encoding())
        if r.returncode != 0:
            say(f"без изменений: задания {task_path(a.name)} нет")
            return 0
        say(f"снято: {task_path(a.name)}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main_wrapper(_main))
