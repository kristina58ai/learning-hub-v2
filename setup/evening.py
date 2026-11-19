"""Вечернее задание 21:00 (AS §3.1 C5, §8.1 шаг 7; D-18, D-23, D-31, D-41): колоды на сегодня и материалы
следующего учебного дня очереди. Запускает Планировщик Windows без окна:

    <папка кода>\\.venv\\Scripts\\pythonw.exe <папка кода>\\setup\\evening.py --data C:\\Coding\\Learning-hub-data

Шаги: `sync_pull` (данные разошлись — стоп, ничего не заказываем) → `lh due <сегодня>` → `lh_nlm deck <сегодня>`
с этим списком → события колоды в журнал своей машины (`lh record deck_ordered|deck_ready|deck_failed`), готовность
ждём повторным вызовом (D-31) до `--wait-ready` с → `lh today --date <завтра>` → `lh_nlm materials <курс> <тема>`
по темам следующего учебного дня (заказ; урок заберёт готовое тем же вызовом) → `sync_push` (GitHub отклонил —
`sync_pull` и ещё раз). Колода привязана к дате (D-23): уже заказанную за дату слой не заказывает повторно.
Итог — строка JSON в `<папка слоя>\\logs\\evening.log`; код выхода 0 — без ошибок, 1 — была ошибка.
Папку данных задание передаёт ключом `--data`: глобальной переменной LH_DATA нет (D-39).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent  # папка кода, где лежат lh/ и lh_nlm/
POLL_S = 30.0
CALL_TIMEOUT_S = 180
NO_NOTEBOOK = "no_notebook"  # статус слоя у курса без блокнота (lh_nlm.commands.NO_NOTEBOOK, D-51)

Call = Callable[[List[str]], Dict[str, Any]]


def make_call(python: str, root: Path, env: Dict[str, str], timeout: float = CALL_TIMEOUT_S) -> Call:
    """Вызов `python -m <модуль> …` с ответом JSON (единый ответ слоя и lh); сбой запуска — ответ-ошибка."""
    import subprocess

    def call(args: List[str]) -> Dict[str, Any]:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            p = subprocess.run([python, "-m", *args], cwd=str(root), env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                               creationflags=flags)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "error": {"kind": "library", "message_ru": f"{args[0]} {args[1]}: {e}", "retry": True}}
        try:
            return json.loads(p.stdout)
        except ValueError:
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-1:] or [f"код {p.returncode}"]
            return {"ok": False, "error": {"kind": "library", "message_ru": f"{args[0]} {args[1]}: {tail[0]}", "retry": True}}
    return call


def deck_recorded(data: Optional[Path], course: str, day: str,
                  types: Tuple[str, ...] = ("deck_ordered", "deck_ready")) -> bool:
    """Есть ли в журнале (любой машины) событие из `types` этого курса за дату (D-47). По умолчанию — deck_ordered
    или deck_ready: тогда сбой вызова в 21:00 не значит, что колода не собралась, — deck_failed не пишем, иначе
    снимем покрытие тем за эту дату; заказ, который чат уже записал, второй раз не пишем."""
    if data is None:
        return False
    for f in sorted((Path(data) / "journal").glob(f"*/{day[:7]}.jsonl")):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue  # оборванная строка — пропускаем, как и lh
            if (isinstance(ev, dict) and ev.get("type") in types and ev.get("course") == course
                    and str((ev.get("data") or {}).get("date")) == day):
                return True
    return False


def _kind(resp: Dict[str, Any]) -> str:
    return str((resp.get("error") or {}).get("kind") or "")


def _record(call: Call, etype: str, course: str, day: str, topics: List[str], report: Dict[str, Any]) -> None:
    r = call(["lh", "record", etype, "--course", course, "--data",
              json.dumps({"date": day, "topics": topics}, ensure_ascii=False)])
    report["events"].append({"type": etype, "course": course, "ok": bool(r.get("ok"))})
    if not r.get("ok"):
        report["errors"].append(f"lh record {etype} {course}: {(r.get('error') or {}).get('message_ru')}")


def run_evening(call: Call, day: dt.date, wait_ready_s: float = 300.0, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic, due_dir: Optional[Path] = None,
                data: Optional[Path] = None) -> Dict[str, Any]:
    d = day.isoformat()
    report: Dict[str, Any] = {"date": d, "steps": [], "events": [], "materials": [], "errors": []}

    pull = call(["lh_nlm", "sync_pull"])
    report["steps"].append({"sync_pull": (pull.get("data") or {}).get("status") if pull.get("ok") else _kind(pull)})
    if not pull.get("ok") and _kind(pull) == "sync" and not (pull.get("error") or {}).get("retry"):
        report["errors"].append("синхронизация не прошла — колоды и материалы не заказаны: "
                                + str(pull["error"].get("message_ru")))  # разошлись, не репозиторий, нет git (D-47)
        return report

    due = call(["lh", "due", d])
    if not due.get("ok"):
        report["errors"].append(f"lh due: {(due.get('error') or {}).get('message_ru')}")
        courses: List[Dict[str, Any]] = []
    else:
        courses = [c for c in due.get("data") or [] if c.get("topics")]
    report["steps"].append({"due": {c["course"]: len(c["topics"]) for c in courses}})

    if courses:
        due_file = Path(due_dir or os.environ.get("TEMP") or ".") / f"lh-evening-due-{d}.json"
        due_file.write_text(json.dumps([{"course": c["course"], "topics": c["topics"]} for c in courses],
                                       ensure_ascii=False), encoding="utf-8")
        topics_of = {c["course"]: list(c.get("topic_ids") or c["topics"]) for c in courses}
        deck = call(["lh_nlm", "deck", d, "--due-file", str(due_file)])
        if not deck.get("ok"):
            report["errors"].append(f"deck: {_kind(deck)} — {(deck.get('error') or {}).get('message_ru')}")
            for c in courses:  # не собралась — темы остаются к следующей колоде, вечером — вчерашняя (R-14)
                if deck_recorded(data, c["course"], d):
                    report["steps"].append({"deck_failed_skipped": c["course"]})  # колоду за дату уже заказал чат (D-47)
                    continue
                _record(call, "deck_failed", c["course"], d, topics_of[c["course"]], report)
        else:
            decks = (deck.get("data") or {}).get("decks") or []
            for x in decks:
                # in_progress — заказ уже был (чат, конец дня); его deck_ordered потерялся — дописываем (lesson_rules §3)
                if x.get("status") == "ordered" or (x.get("status") == "in_progress"
                                                    and not deck_recorded(data, x["course"], d)):
                    _record(call, "deck_ordered", x["course"], d, topics_of.get(x["course"], x.get("topics") or []), report)
            # блокнота у курса ещё нет (D-51) — колоду не заказали, ждать нечего, событий колоды нет
            no_notebook = sorted(x["course"] for x in decks if x.get("status") == NO_NOTEBOOK)
            pending = {x["course"] for x in decks if x.get("status") not in ("ready", NO_NOTEBOOK)}
            ready_now = {x["course"] for x in decks if x.get("status") == "ready"}
            deadline = clock() + wait_ready_s
            while pending and clock() < deadline:
                sleep(POLL_S)
                again = call(["lh_nlm", "deck", d, "--due-file", str(due_file)])
                if not again.get("ok"):
                    continue  # перебой во время сборки (T-13) — следующий опрос
                for x in (again.get("data") or {}).get("decks") or []:
                    if x.get("course") in pending and x.get("status") == "ready":
                        pending.discard(x["course"])
                        ready_now.add(x["course"])
            for course in sorted(ready_now):
                if deck_recorded(data, course, d, ("deck_ready",)):
                    report["steps"].append({"deck_ready_skipped": course})  # готовность уже записал чат
                    continue
                _record(call, "deck_ready", course, d, topics_of.get(course, []), report)
            report["steps"].append({"deck": {"ready": sorted(ready_now), "not_ready": sorted(pending),
                                             "no_notebook": no_notebook}})
        try:
            due_file.unlink()
        except OSError:
            pass

    nxt = call(["lh", "today", "--date", (day + dt.timedelta(days=1)).isoformat()])
    if not nxt.get("ok"):
        report["errors"].append(f"lh today: {(nxt.get('error') or {}).get('message_ru')}")
    else:
        for c in (nxt.get("data") or {}).get("courses") or []:
            if not c.get("notebook_id"):  # блокнот не заведён (D-51) — материалы не из чего строить, не зовём
                report["materials"] += [{"course": c["id"], "topic": t["title"], "status": NO_NOTEBOOK}
                                        for t in c.get("next_topics") or []]
                continue
            for t in c.get("next_topics") or []:
                r = call(["lh_nlm", "materials", c["id"], t["title"]])
                item = {"course": c["id"], "topic": t["title"],
                        "status": (r.get("data") or {}).get("status") if r.get("ok") else _kind(r)}
                report["materials"].append(item)
                if not r.get("ok"):
                    report["errors"].append(f"materials {c['id']} «{t['title']}»: {(r.get('error') or {}).get('message_ru')}")

    push = call(["lh_nlm", "sync_push"])
    if not push.get("ok") and "sync_pull" in str((push.get("error") or {}).get("message_ru")):
        call(["lh_nlm", "sync_pull"])
        push = call(["lh_nlm", "sync_push"])
    report["steps"].append({"sync_push": (push.get("data") or {}).get("status") if push.get("ok") else _kind(push)})
    if not push.get("ok"):
        report["errors"].append(f"sync_push: {(push.get('error') or {}).get('message_ru')}")
    return report


def _log(report: Dict[str, Any]) -> Path:
    base = Path(os.environ.get("LH_LOCAL") or (Path(os.environ.get("USERPROFILE") or Path.home()) / ".learning-hub"))
    log = base / "logs" / "evening.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": dt.datetime.now().astimezone().isoformat(timespec="seconds"), **report},
                           ensure_ascii=False) + "\n")
    return log


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="evening", description="Вечернее задание Learning-hub: колоды и материалы")
    p.add_argument("--data", required=True, help="папка данных хаба (LH_DATA)")
    p.add_argument("--day", help="ГГГГ-ММ-ДД, по умолчанию сегодня")
    p.add_argument("--wait-ready", type=float, default=300.0, help="сколько секунд ждать готовности колод")
    a = p.parse_args(argv)
    env = dict(os.environ, LH_DATA=str(Path(a.data)), PYTHONIOENCODING="utf-8")
    # pythonw запускает дочерние python без окна; для команд нужен консольный python.exe рядом
    python = str(Path(sys.executable).with_name("python.exe")) if Path(sys.executable).name.lower() == "pythonw.exe" \
        else sys.executable
    day = dt.date.fromisoformat(a.day) if a.day else dt.date.today()
    report = run_evening(make_call(python, ROOT, env), day, a.wait_ready, data=Path(a.data))
    log = _log(report)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        print(json.dumps(report, ensure_ascii=False, indent=1))
        print(f"журнал: {log}")
    except (AttributeError, ValueError):
        pass  # pythonw: stdout нет — итог в журнале
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
