"""Задания Windows (setup/win_tasks.py): XML задания, команды schtasks, разбор whoami и событий — без Планировщика."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))

import win_tasks  # noqa: E402
from setup_common import SetupError  # noqa: E402

NS = {"t": win_tasks.TASK_NS}
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
ROOT = Path("C:/Coding/Learning-hub")


def parse(text: str) -> ET.Element:
    return ET.fromstring(text.split("\n", 1)[1])


def tags(el: ET.Element) -> list:
    return [c.tag.split("}", 1)[1] for c in el]


class TaskXmlTests(unittest.TestCase):
    def setUp(self):
        self.xml = win_tasks.build_task_xml("auth-refresh", ROOT, SID, dt.date(2026, 11, 18))
        self.task = parse(self.xml)

    def test_declaration_and_uri(self):
        self.assertTrue(self.xml.startswith('<?xml version="1.0" encoding="UTF-16"?>'))
        self.assertEqual(self.task.findtext("t:RegistrationInfo/t:URI", namespaces=NS), "\\Learning-hub\\auth-refresh")

    def test_daily_trigger_at_2045_in_schema_order(self):
        cal = self.task.find("t:Triggers/t:CalendarTrigger", NS)
        self.assertEqual(tags(cal), ["StartBoundary", "Enabled", "ScheduleByDay"])
        self.assertEqual(cal.findtext("t:StartBoundary", namespaces=NS), "2026-11-18T20:45:00")
        self.assertEqual(cal.findtext("t:ScheduleByDay/t:DaysInterval", namespaces=NS), "1")

    def test_vpn_event_trigger(self):
        ev = self.task.find("t:Triggers/t:EventTrigger", NS)
        self.assertEqual(tags(ev), ["Enabled", "Subscription", "Delay"])
        self.assertEqual(ev.findtext("t:Delay", namespaces=NS), "PT1M")
        query = ET.fromstring(ev.findtext("t:Subscription", namespaces=NS))
        select = query.find("Query/Select")
        self.assertEqual(select.get("Path"), "Microsoft-Windows-NetworkProfile/Operational")
        self.assertIn("EventID=10000", select.text)
        self.assertIn("Data[@Name='Name']='happ-default-tun'", select.text)

    def test_principal_and_settings(self):
        p = self.task.find("t:Principals/t:Principal", NS)
        self.assertEqual(p.findtext("t:UserId", namespaces=NS), SID)
        self.assertEqual(p.findtext("t:LogonType", namespaces=NS), "InteractiveToken")
        self.assertEqual(p.findtext("t:RunLevel", namespaces=NS), "LeastPrivilege")
        s = self.task.find("t:Settings", NS)
        expect = {"StartWhenAvailable": "true", "DisallowStartIfOnBatteries": "false", "StopIfGoingOnBatteries": "false",
                  "MultipleInstancesPolicy": "IgnoreNew", "ExecutionTimeLimit": "PT5M", "WakeToRun": "false",
                  "AllowStartOnDemand": "true", "RunOnlyIfNetworkAvailable": "false", "Hidden": "false"}
        for tag, value in expect.items():
            self.assertEqual(s.findtext(f"t:{tag}", namespaces=NS), value, tag)

    def test_action_is_windowless_layer_from_main_checkout(self):
        exe = self.task.find("t:Actions/t:Exec", NS)
        self.assertEqual(exe.findtext("t:Command", namespaces=NS), str(ROOT / ".venv" / "Scripts" / "pythonw.exe"))
        self.assertEqual(exe.findtext("t:Arguments", namespaces=NS), "-m lh_nlm auth_refresh")
        self.assertEqual(exe.findtext("t:WorkingDirectory", namespaces=NS), str(ROOT))
        self.assertNotIn("worktrees", self.xml)

    def test_hourly_adds_repetition_first(self):
        cal = parse(win_tasks.build_task_xml("auth-refresh", ROOT, SID, dt.date(2026, 11, 18), hourly=True)).find(
            "t:Triggers/t:CalendarTrigger", NS)
        self.assertEqual(tags(cal)[0], "Repetition")
        self.assertEqual(cal.findtext("t:Repetition/t:Interval", namespaces=NS), "PT1H")

    def test_file_is_utf16_with_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = win_tasks.write_task_xml(self.xml, Path(tmp) / "t.xml")
            raw = path.read_bytes()
            self.assertIn(raw[:2], (b"\xff\xfe", b"\xfe\xff"))
            self.assertIn("продление входа", raw.decode("utf-16"))

    def test_evening_task_has_no_vpn_trigger_and_gets_data(self):
        with self.assertRaises(SetupError):
            win_tasks.build_task_xml("evening", ROOT, SID, dt.date(2026, 11, 18))
        task = parse(win_tasks.build_task_xml("evening", ROOT, SID, dt.date(2026, 11, 18),
                                              data=Path("C:/Coding/Learning-hub-data")))
        triggers = task.find("t:Triggers", NS)
        self.assertEqual(tags(triggers), ["CalendarTrigger"])
        self.assertEqual(triggers.findtext("t:CalendarTrigger/t:StartBoundary", namespaces=NS), "2026-11-18T21:00:00")
        self.assertEqual(task.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS), "PT30M")
        args = task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
        self.assertEqual(args, f'"{ROOT}\\setup\\evening.py" --data "{Path("C:/Coding/Learning-hub-data")}"')
        self.assertEqual(task.findtext("t:RegistrationInfo/t:URI", namespaces=NS), "\\Learning-hub\\evening")

    def test_bad_network_name_and_unknown_task(self):
        with self.assertRaises(SetupError):
            win_tasks.vpn_subscription("x']] or *[")
        with self.assertRaises(SetupError):
            win_tasks.task_path("evening-unknown")


class CommandTests(unittest.TestCase):
    def test_schtasks_commands(self):
        self.assertEqual(win_tasks.schtasks_create("auth-refresh", Path("C:/x/t.xml")),
                         ["schtasks", "/create", "/tn", "\\Learning-hub\\auth-refresh", "/xml", str(Path("C:/x/t.xml")), "/f"])
        self.assertEqual(win_tasks.schtasks_run("auth-refresh")[:3], ["schtasks", "/run", "/tn"])
        self.assertEqual(win_tasks.schtasks_delete("auth-refresh")[-1], "/f")
        self.assertTrue(win_tasks.task_path("auth-refresh").isascii())

    def test_status_uses_language_independent_fields(self):
        cmd = win_tasks.status_command("auth-refresh")
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("Get-ScheduledTaskInfo", cmd[-1])
        self.assertIn("ConvertTo-Json", cmd[-1])

    def test_parse_sid(self):
        self.assertEqual(win_tasks.parse_sid('"desktop-f0kal6i\\\x8f\xa8\xe5\xae\xad","' + SID + '"\r\n'), SID)
        with self.assertRaises(SetupError):
            win_tasks.parse_sid("")

    def test_install_needs_venv_then_calls_schtasks(self):
        calls = []

        def runner(cmd, cwd=None, timeout=None, env=None, **kw):
            calls.append([str(c) for c in cmd])
            if cmd[0] == "whoami":
                return subprocess.CompletedProcess(cmd, 0, f'"pc\\user","{SID}"\n', "")
            return subprocess.CompletedProcess(cmd, 0, "SUCCESS", "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(SetupError):
                win_tasks.install("auth-refresh", False, runner, root=root, today=dt.date(2026, 11, 18))
            pyw = root / ".venv" / "Scripts" / "pythonw.exe"
            pyw.parent.mkdir(parents=True)
            pyw.write_text("", encoding="utf-8")
            old = win_tasks.lh_local_default
            win_tasks.lh_local_default = lambda: root / ".learning-hub"
            try:
                out = win_tasks.install("auth-refresh", False, runner, root=root, today=dt.date(2026, 11, 18))
            finally:
                win_tasks.lh_local_default = old
            self.assertIn("schtasks", calls[-1])
            xml_file = Path(calls[-1][calls[-1].index("/xml") + 1])
            self.assertTrue(xml_file.is_file())
            self.assertIn(str(pyw), xml_file.read_text(encoding="utf-16"))
            self.assertTrue(out[0].startswith("задание поставлено"))


class NetworkEventsTests(unittest.TestCase):
    SAMPLE = (
        "<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><EventID>10000</EventID>"
        "<TimeCreated SystemTime='2026-11-17T16:30:02.1Z'/></System><EventData><Data Name='Name'>happ-default-tun</Data>"
        "<Data Name='Category'>0</Data></EventData></Event>"
        "<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><EventID>10001</EventID>"
        "<TimeCreated SystemTime='2026-11-17T16:29:00.0Z'/></System><EventData><Data Name='Name'>Keenetic-1442</Data>"
        "</EventData></Event>")

    def test_parse_events(self):
        events = win_tasks.parse_network_events(self.SAMPLE)
        self.assertEqual(events[0], {"time": "2026-11-17T16:30:02.1Z", "event": "подключена", "name": "happ-default-tun"})
        self.assertEqual(events[1]["event"], "отключена")

    def test_garbage_is_refused(self):
        with self.assertRaises(SetupError):
            win_tasks.parse_network_events("<Event><")


if __name__ == "__main__":
    unittest.main()
