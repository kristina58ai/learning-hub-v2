# Установка машины Learning-hub

Скрипты ставят на Windows всё, что нужно урокам: окружение слоя команд, папку слоя, задания Планировщика, сервер
`lh-nlm` в Claude Desktop и папку данных. Все на Python (только стандартная библиотека), у каждого есть откат,
повтор безопасен. Решения — в памяти проекта DEV-HUB: D-38 (порядок), D-39 (папка слоя), D-40 (продление входа);
ловушки T-06 (настройки Claude Desktop), T-18 (перенаправление папок приложением из Store).

**Запускать из обычного терминала** (PowerShell, cmd или Claude Code в терминале) — не изнутри Claude Desktop:
приложение из Store перенаправит запись в свой пакет, скрипты такой запуск отклоняют. Python — 3.12 явно
(`py -3.12`): на ПК Python 3.13 сломан. Скрипты сами находят основную папку кода, даже если запущены из рабочей
копии ветки: окружение и задания смотрят в `C:\Coding\Learning-hub`.

## Порядок

| Шаг | Команда | Что получится | Откат |
|---|---|---|---|
| 0 | `git clone https://github.com/kristina58ai/learning-hub-v2 C:\Coding\Learning-hub` и `git clone https://github.com/kristina58ai/learning-hub-data C:\Coding\Learning-hub-data` | код и данные (env_registry §1, §3) | — |
| 1 | `py -3.12 setup\layer_venv.py create`, затем `… check --tests C:\Coding\Learning-hub` | `C:\Coding\Learning-hub\.venv`: `lh_nlm\requirements.txt` с точными версиями `setup\constraints.txt`; все автотесты без пропусков | `layer_venv.py remove --yes` |
| 2 | `py -3.12 setup\user_env.py set` | переменная пользователя `LH_LOCAL` = `%USERPROFILE%\.learning-hub` (журнал, заказы, выгрузка, копии настроек) | `user_env.py unset` |
| 3 | вход в Google через Firefox (VPN включён): `C:\Coding\Learning-hub\.venv\Scripts\notebooklm.exe login --browser-cookies firefox` | `%USERPROFILE%\.notebooklm\` (D-04); на ноутбуке уже есть с 10.11 | — |
| 4 | `C:\Coding\Learning-hub\.venv\Scripts\python.exe -m lh_nlm health` (VPN включён, из `C:\Coding\Learning-hub`) | `{"ok": true}`; иначе — сменить сервер VPN (T-14) | — |
| 5 | `py -3.12 setup\win_tasks.py install auth-refresh`, проверка `… run auth-refresh` и `… status` | задание `\Learning-hub\auth-refresh`: 20:45 ежедневно, пропущенное — при первой возможности, при подключении VPN | `win_tasks.py remove auth-refresh` |
| 6 | папка данных — в PowerShell из `C:\Coding\Learning-hub` (глобальной `LH_DATA` нет, D-39): `$env:LH_DATA = 'C:\Coding\Learning-hub-data'`, затем `.venv\Scripts\python.exe -m lh_nlm sync_pull` → `.venv\Scripts\python.exe -m lh init --machine <имя машины>` → `.venv\Scripts\python.exe -m lh_nlm sync_push` | `.machine` (вне git), первый коммит или свежие данные | — |
| 7 | закрыть Claude Desktop полностью (и в трее), `py -3.12 setup\claude_mcp.py add --data C:\Coding\Learning-hub-data`, запустить приложение | сервер `lh-nlm` в новых чатах и в Cowork | `claude_mcp.py remove`; точный откат — копия из `%USERPROFILE%\.learning-hub\setup\backups\` |
| 8 | **только на ноутбуке** (D-47): `py -3.12 setup\win_tasks.py install evening --data C:\Coding\Learning-hub-data`, проверка `… run evening` и `… status evening` | задание `\Learning-hub\evening`: 21:00 ежедневно, пропущенное — при первой возможности; колоды на сегодня и материалы следующего дня, итог — `%USERPROFILE%\.learning-hub\logs\evening.log` | `win_tasks.py remove evening` |

Имя машины — латиницей: ноутбук `desktop-f0kal6i`, ПК `desktop-sesojbv` (env_registry §2). Часовой пояс Windows —
UTC+05:00 без летнего времени, до шага 5 (D-50): «(UTC+05:00) Астана» — `powershell Set-TimeZone -Id 'Qyzylorda
Standard Time'`; «(UTC+05:00) Ашхабад, Ташкент» (`West Asia Standard Time`), который ставит Windows сама, тоже
годится. Задания идут по местному времени, песочница Cowork — по `TZ` из `project_instructions.md`.

## Проверки и полезное

- `py -3.12 setup\layer_venv.py check` — окружение: Python, версии, импорт, `pip check`.
- `py -3.12 setup\user_env.py show` — что в реестре и в этом окне (уже открытые окна переменную не видят).
- `py -3.12 setup\win_tasks.py status [auth-refresh|evening]` — последний запуск задания и результат (0 — ок,
  1 — ошибка: вид и текст — в журнале задания, 2 — неверный вызов: например, скрипта ещё нет в основной папке).
- `py -3.12 setup\win_tasks.py vpn-events` — последние подключения сетей; имя сети туннеля VPN на этой машине
  (по умолчанию `happ-default-tun`; другое — ключом скрипта перед командой:
  `win_tasks.py --vpn-network <имя> install auth-refresh`). Если задание не срабатывает от включения VPN —
  `install auth-refresh --hourly` (повтор раз в час).
- `py -3.12 setup\claude_mcp.py find | ps | show` — где файл настроек, какие процессы приложения живы, что записано.
  Проверка на копии: `add --config <копия> --data …`, `diff --config <оригинал> --with <копия>`, `remove --config <копия>`.
- Журнал слоя — `%USERPROFILE%\.learning-hub\logs\lh-nlm.log`; копии настроек Claude — `…\.learning-hub\setup\backups\`;
  журналы MCP приложения — `%LOCALAPPDATA%\Claude\logs\mcp-server-lh-nlm.log`.
- После слияния ветки в `main` основная папка кода должна быть на свежем `main` (`git pull --ff-only`), а Claude
  Desktop — перезапущен: запущенный сервер держит прежний код до перезапуска.
