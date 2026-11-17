"""Синхронизация репозитория данных через git Windows (D-21, ADR-007, AS §3.3; вид ошибки `sync` — D-30).

- `pull` — взять свежее: только перемотка (`merge --ff-only`); разошлись — стоп, слияние вручную.
- `push` — отправить: `add -A`, коммит «sync(<машина>): <время>», push; на GitHub есть новое — стоп,
  сначала `pull`. Без автослияния: каждая машина пишет в свою папку журнала, конфликт — сигнал оператору.
Git вызывается без вопросов в терминале (`GIT_TERMINAL_PROMPT=0`), с таймаутом.
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import data_dir, machine_name
from .response import LayerError

GIT_TIMEOUT_S = 20  # push — вдвое; вместе укладываются в бюджет команды ~60 с


def _env() -> Dict[str, str]:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "LANG": "C"})
    return env


def git(repo: Path, *args: str, timeout: int = GIT_TIMEOUT_S) -> subprocess.CompletedProcess:
    try:
        # stdin=DEVNULL: под MCP-сервером вход — канал протокола; git его не читает и ничего не спрашивает
        return subprocess.run(["git", "-C", str(repo), *args], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=_env(), timeout=timeout)
    except FileNotFoundError:
        raise LayerError("sync", "Git не найден на компьютере — синхронизация невозможна", retry=False)
    except subprocess.TimeoutExpired:
        raise LayerError("sync", "Git не ответил вовремя (нет связи с GitHub?) — повтори позже", retry=True)


def _tail(p: subprocess.CompletedProcess) -> str:
    lines = (p.stderr or p.stdout or "").strip().splitlines()
    return lines[-1][:300] if lines else f"код {p.returncode}"


def _repo() -> Path:
    repo = data_dir(required=True)
    if not (repo / ".git").exists():
        raise LayerError("sync", f"Папка данных — не репозиторий git: {repo}", retry=False)
    return repo


def _branch(repo: Path) -> str:
    p = git(repo, "symbolic-ref", "--short", "HEAD")
    if p.returncode != 0:
        raise LayerError("sync", "В репозитории данных не выбрана ветка (отсоединённая голова) — разберись вручную",
                         retry=False, detail=_tail(p))
    return p.stdout.strip()


def _has_commits(repo: Path) -> bool:
    return git(repo, "rev-parse", "--verify", "-q", "HEAD").returncode == 0


def _fetch(repo: Path) -> None:
    p = git(repo, "fetch", "--quiet", "origin")
    if p.returncode != 0:
        raise LayerError("sync", "Нет связи с GitHub — синхронизация данных не выполнена, повтори позже",
                         retry=True, detail=_tail(p))


def _remote_exists(repo: Path, branch: str) -> bool:
    return git(repo, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}").returncode == 0


def _ahead_behind(repo: Path, branch: str) -> Tuple[int, int]:
    p = git(repo, "rev-list", "--left-right", "--count", f"HEAD...origin/{branch}")
    if p.returncode != 0:
        raise LayerError("sync", "Не удалось сравнить с GitHub", retry=True, detail=_tail(p))
    ahead, behind = (int(x) for x in p.stdout.split())
    return ahead, behind


def _head(repo: Path) -> Optional[str]:
    p = git(repo, "rev-parse", "--short", "HEAD")
    return p.stdout.strip() if p.returncode == 0 else None


def _changed(repo: Path) -> List[str]:
    p = git(repo, "status", "--porcelain")
    return [line[3:] for line in p.stdout.splitlines() if line.strip()]


DIVERGED = ("Данные разошлись: и на другой машине, и здесь есть свои изменения. Автослияния нет — "
            "слей вручную (или попроси помощи), потом повтори")


def pull() -> Dict[str, object]:
    repo = _repo()
    branch = _branch(repo)
    _fetch(repo)
    if not _remote_exists(repo, branch):
        return {"status": "nothing_on_github", "branch": branch, "head": _head(repo)}
    if not _has_commits(repo):
        p = git(repo, "merge", "--ff-only", f"origin/{branch}")
        if p.returncode != 0:
            raise LayerError("sync", "Не удалось взять данные с GitHub в пустую папку", retry=False, detail=_tail(p))
        return {"status": "pulled", "branch": branch, "commits": None, "head": _head(repo)}
    ahead, behind = _ahead_behind(repo, branch)
    if behind == 0:
        return {"status": "up_to_date", "branch": branch, "ahead": ahead, "head": _head(repo)}
    if ahead > 0:
        raise LayerError("sync", DIVERGED, retry=False, detail=f"ahead={ahead} behind={behind}")
    p = git(repo, "merge", "--ff-only", f"origin/{branch}")
    if p.returncode != 0:
        raise LayerError("sync", "Перемотка не удалась: несохранённые правки здесь мешают свежим с GitHub — "
                                 "сначала sync_push, потом sync_pull", retry=False, detail=_tail(p))
    return {"status": "pulled", "branch": branch, "commits": behind, "head": _head(repo)}


def push() -> Dict[str, object]:
    repo = _repo()
    branch = _branch(repo)
    committed = False
    changed = _changed(repo)
    if changed:
        p = git(repo, "add", "-A")
        if p.returncode != 0:
            raise LayerError("sync", "git add не прошёл", retry=False, detail=_tail(p))
        msg = f"sync({machine_name()}): {datetime.now():%Y-%m-%d %H:%M}"
        p = git(repo, "commit", "-q", "-m", msg)
        if p.returncode != 0:
            raise LayerError("sync", "Коммит данных не прошёл (имя и почта пользователя git заданы?)", retry=False,
                             detail=_tail(p))
        committed = True
    if not _has_commits(repo):
        return {"status": "nothing_to_push", "branch": branch, "head": None}
    _fetch(repo)
    if _remote_exists(repo, branch):
        ahead, behind = _ahead_behind(repo, branch)
        if behind > 0:
            msg = ("На GitHub есть новые данные — сначала sync_pull" if ahead == 0 else
                   "Данные разошлись: на GitHub есть новое, здесь — своё. Сначала sync_pull; не перематывается — "
                   "слей вручную")
            raise LayerError("sync", msg, retry=False, detail=f"ahead={ahead} behind={behind}")
        if ahead == 0:
            return {"status": "nothing_to_push", "branch": branch, "head": _head(repo)}
    else:
        ahead = None
    p = git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}", timeout=GIT_TIMEOUT_S * 2)
    if p.returncode != 0:
        text = (p.stderr or "").lower()
        if "rejected" in text or "non-fast-forward" in text or "fetch first" in text:
            raise LayerError("sync", "GitHub отклонил отправку: там есть новое — сначала sync_pull", retry=False,
                             detail=_tail(p))
        raise LayerError("sync", "Нет связи с GitHub — данные не отправлены, повтори позже", retry=True,
                         detail=_tail(p))
    return {"status": "pushed", "branch": branch, "commits": ahead, "committed": committed,
            "files": changed, "head": _head(repo)}
