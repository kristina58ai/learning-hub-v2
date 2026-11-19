"""Сквозное: совместимость с Python 3.10, скорость today на годе журнала (AS §13), связка со слоем команд (D-29)."""
import ast
import asyncio
import contextlib
import io
import json
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

from lh import cli
from lh_fixtures import DataDir, at

REPO = Path(__file__).resolve().parents[1]


class Py310Test(unittest.TestCase):
    def test_sources_parse_as_python_310(self):
        for pkg in ("lh", "lh_nlm"):
            for f in sorted((REPO / pkg).rglob("*.py")):
                with self.subTest(file=str(f.relative_to(REPO))):
                    ast.parse(f.read_text(encoding="utf-8"), filename=str(f), feature_version=(3, 10))


class SpeedTest(unittest.TestCase):
    def test_today_under_two_seconds_on_a_year(self):
        d = DataDir("laptop")
        try:
            courses = [("ML", "main", "A"), ("Логика", "support", "A"), ("Статистика", "main", "B"),
                       ("Английский", "support", "B")]
            for cid, role, day in courses:
                d.course(cid, role=role, day=day)
                d.program(cid, [(f"{cid}{i}", f"Тема {i}") for i in range(60)])
            # год журнала одной строкой на событие — пишем файлы прямо, без 4000 открытий файла
            lines = {}
            start = date(2025, 11, 18)
            counter = {c[0]: 0 for c in courses}
            for n in range(250):
                day = start + timedelta(days=int(n * 1.4))
                kind = ("A", "B", "A", "B", "A", "B", "check")[n % 7]
                evs = [("day_started", None, None, {"queue_pos": n, "kind": kind}, 9)]
                for cid, _, cday in courses:
                    if kind != "check" and cday != kind:
                        continue
                    i = counter[cid] % 60
                    counter[cid] += 1
                    tid = f"{cid}{i}"
                    evs += [("lesson_started", cid, None, {"topics": [tid]}, 10),
                            ("minitest_answer", cid, f"{cid}{max(i - 1, 0)}", {"correct": n % 5 != 0}, 10),
                            ("topic_passed", cid, tid, {}, 11),
                            ("lesson_closed", cid, None, {}, 11)]
                evs.append(("day_completed", None, None, {}, 20))
                for typ, cid, tid, data, hour in evs:
                    rec = {"ts": at(day.isoformat(), hour).isoformat(), "machine": "laptop", "type": typ, "data": data}
                    if cid:
                        rec["course"] = cid
                    if tid:
                        rec["topic"] = tid
                    lines.setdefault(f"{day:%Y-%m}", []).append(json.dumps(rec, ensure_ascii=False))
            folder = d.root / "journal" / "laptop"
            folder.mkdir(parents=True, exist_ok=True)
            total = 0
            for month, recs in lines.items():
                (folder / f"{month}.jsonl").write_text('{"format": 1}\n' + "\n".join(recs) + "\n", encoding="utf-8")
                total += len(recs)
            self.assertGreater(total, 1500)
            out = io.StringIO()
            t0 = time.perf_counter()
            with contextlib.redirect_stdout(out):
                code = cli.main(["today", "--date", "2026-11-18"])
            took = time.perf_counter() - t0
            self.assertEqual(code, 0, out.getvalue()[:500])
            self.assertLess(took, 2.0, f"today за {took:.2f} с на {total} событиях")
        finally:
            d.close()


class LayerLinkTest(unittest.TestCase):
    """Слой команд берёт темы со сроком у настоящего `python -m lh due` (без --due-file)."""

    def setUp(self):
        self.d = DataDir("laptop")
        self.d.course("ML")
        self.d.program("ML", [("gd", "Градиентный спуск"), ("lr", "Линейная регрессия")])
        self.d.lesson("ML", "2026-11-02", ["gd"], passed=["gd"])

    def tearDown(self):
        self.d.close()

    def test_layer_due_load_reads_real_lh(self):
        from lh_nlm.due import load

        got = load("2026-11-09")
        self.assertEqual(got, [{"course": "ML", "topics": ["Градиентный спуск"]}])

    def test_layer_deck_orders_from_real_lh(self):
        from lh_nlm.commands import Layer
        from lh_nlm_fakes import FakeExecutor

        fake = FakeExecutor(courses=("ML",))  # блокнот заведён на старте курса (D-51)
        r = asyncio.run(Layer(lambda: fake).deck("2026-11-09"))
        self.assertTrue(r["ok"], r)
        self.assertEqual([(x["deck"], x["topics"], x["status"]) for x in r["data"]["decks"]],
                         [("ML 2026-11-09", ["Градиентный спуск"], "ordered")])
        nb = next(iter(fake.notebooks.values()))
        self.assertEqual(nb.title, "LH · ML")
        self.assertNotIn("create_notebook", fake.calls)


if __name__ == "__main__":
    unittest.main()
