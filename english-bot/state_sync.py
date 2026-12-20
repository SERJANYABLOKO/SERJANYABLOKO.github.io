# -*- coding: utf-8 -*-
"""Шифрованная синхронизация базы бота с GitHub (для запуска в GitHub Actions).

В GitHub Actions бот запускается на чистом раннере, поэтому база между
запусками хранится в отдельной ветке `bot-state` репозитория в зашифрованном
виде (Fernet, ключ — секрет STATE_KEY). Каждая синхронизация создаёт
orphan-коммит без родителей и force-обновляет ветку, чтобы история не
разрасталась. Публичный репозиторий видит только шифротекст.

Локально синхронизация не нужна: она включается переменной STATE_SYNC=1.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("english-bot.state")

API = "https://api.github.com"
STATE_PATH = "english-bot/state/bot.db.enc"
STATE_BRANCH = "bot-state"


class StateSyncError(RuntimeError):
    """Ошибка синхронизации состояния (понятный текст для лога)."""


class GitHubState:
    """Зашифрованный файл состояния в ветке bot-state через GitHub Git Data API."""

    def __init__(self, repo: str, token: str, key: str,
                 path: str = STATE_PATH, branch: str = STATE_BRANCH, api: str = API):
        self.repo = repo
        self.token = token
        self.path = path
        self.branch = branch
        self.api = api.rstrip("/")
        try:
            from cryptography.fernet import Fernet, InvalidToken
        except Exception as exc:  # pragma: no cover - зависит от окружения
            raise StateSyncError(
                "Для STATE_SYNC=1 нужен пакет cryptography (pip install cryptography)"
            ) from exc
        self._invalid_token = InvalidToken
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except Exception as exc:
            raise StateSyncError("STATE_KEY должен быть ключом Fernet (32 байта в base64)") from exc

    # ------------------------------------------------------------ шифрование
    def encrypt(self, plain: bytes) -> bytes:
        return self._fernet.encrypt(plain)

    def decrypt(self, enc: bytes) -> bytes:
        try:
            return self._fernet.decrypt(enc)
        except self._invalid_token as exc:
            raise StateSyncError("Не удалось расшифровать состояние: проверь секрет STATE_KEY") from exc

    # ------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, payload: dict | None = None, raw: bool = False):
        url = path if path.startswith("http") else f"{self.api}/repos/{self.repo}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "serjantlab-english-bot",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read()
                if raw:
                    return resp.status, body
                return resp.status, (json.loads(body.decode("utf-8")) if body.strip() else {})
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")
        except Exception as exc:
            return 0, f"{type(exc).__name__}: {exc}"

    def download(self) -> bytes | None:
        """Скачивает шифротекст состояния. None — состояния ещё нет."""
        url = f"{self.api}/repos/{self.repo}/contents/{self.path}?ref={self.branch}"
        status, body = self._request("GET", url, raw=True)
        if status == 404:
            return None
        if status != 200 or not isinstance(body, bytes):
            raise StateSyncError(f"GET state: HTTP {status}: {str(body)[:200]}")
        return body

    def upload(self, enc: bytes) -> None:
        """Публикует шифротекст в ветку bot-state одним orphan-коммитом."""
        b64 = base64.b64encode(enc).decode("ascii")
        status, blob = self._request("POST", "/git/blobs", {"content": b64, "encoding": "base64"})
        if status not in (200, 201) or not isinstance(blob, dict):
            raise StateSyncError(f"create blob: HTTP {status}: {str(blob)[:200]}")
        status, tree = self._request("POST", "/git/trees", {
            "tree": [{"path": self.path, "mode": "100644", "type": "blob", "sha": blob["sha"]}],
        })
        if status not in (200, 201) or not isinstance(tree, dict):
            raise StateSyncError(f"create tree: HTTP {status}: {str(tree)[:200]}")
        status, commit = self._request("POST", "/git/commits", {
            "message": "chore(bot): state sync [skip ci]", "tree": tree["sha"], "parents": [],
        })
        if status not in (200, 201) or not isinstance(commit, dict):
            raise StateSyncError(f"create commit: HTTP {status}: {str(commit)[:200]}")
        status, res = self._request("PATCH", f"/git/refs/heads/{self.branch}",
                                    {"sha": commit["sha"], "force": True})
        if status in (404, 422):
            # ветки ещё нет — создаём её на этом коммите
            status, res = self._request("POST", "/git/refs",
                                        {"ref": f"refs/heads/{self.branch}", "sha": commit["sha"]})
        if status not in (200, 201):
            raise StateSyncError(f"update ref: HTTP {status}: {str(res)[:200]}")


class StateSync:
    """Снимки SQLite-базы и их публикация в GitHub с заданным интервалом."""

    def __init__(self, db_path: str | Path, state: GitHubState | None = None,
                 interval: float | None = None):
        self.db_path = Path(db_path)
        if interval is None:
            raw = os.environ.get("STATE_SYNC_INTERVAL", "").strip()
            # 30 секунд: каждый push — 4 запроса к GitHub API, лимит GITHUB_TOKEN — 1000 запросов/час
            interval = float(raw) if raw.replace(".", "", 1).isdigit() else 30.0
        self.interval = max(2.0, float(interval))
        if state is None:
            repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
            token = os.environ.get("GITHUB_TOKEN", "").strip()
            key = os.environ.get("STATE_KEY", "").strip()
            if not repo or not token:
                raise StateSyncError("STATE_SYNC=1: нужны переменные GITHUB_REPOSITORY и GITHUB_TOKEN")
            if not key:
                raise StateSyncError("STATE_SYNC=1: не задан секрет STATE_KEY (ключ Fernet)")
            state = GitHubState(repo, token, key)
        self.state = state
        self._storage = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sig: tuple | None = None
        self._last_error = ""

    # ------------------------------------------------------------ загрузка
    def pull(self) -> bool:
        """Скачивает и расшифровывает базу до открытия Storage.

        Возвращает True, если состояние было загружено. При ошибке бросает
        StateSyncError: стартовать с чистой базой в этом случае нельзя,
        иначе можно перезаписать данные пользователей.
        """
        enc = self.state.download()
        if enc is None:
            log.info("Состояние на GitHub ещё не сохранено — стартуем с чистой базы")
            return False
        plain = self.state.decrypt(enc)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            if p.exists():
                p.unlink()
        self.db_path.write_bytes(plain)
        log.info("Состояние загружено из GitHub (%d байт в базе)", len(plain))
        return True

    # ------------------------------------------------------------ снимок/отправка
    def _snapshot(self) -> bytes:
        storage = self._storage
        with tempfile.TemporaryDirectory() as tmp:
            dst_path = Path(tmp) / "snap.db"
            dst = sqlite3.connect(str(dst_path))
            try:
                with storage._lock:
                    storage.conn.backup(dst)
            finally:
                dst.close()
            return dst_path.read_bytes()

    def _signature(self) -> tuple:
        parts = []
        for suffix in ("", "-wal"):
            p = Path(str(self.db_path) + suffix)
            try:
                st = p.stat()
                parts.append((st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append(None)
        return tuple(parts)

    def push_if_changed(self, force: bool = False) -> bool:
        if self._storage is None:
            return False
        with self._lock:
            sig = self._signature()
            if not force and sig == self._last_sig:
                return False
            try:
                plain = self._snapshot()
                self.state.upload(self.state.encrypt(plain))
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"
                if msg != self._last_error:
                    log.warning("Синхронизация состояния не удалась: %s", msg)
                    self._last_error = msg
                return False
            self._last_sig = self._signature()
            self._last_error = ""
            log.info("Состояние сохранено в GitHub (%d байт в базе)", len(plain))
            return True

    # ------------------------------------------------------------ поток
    def start(self, storage, push_initial: bool = False) -> None:
        """Запускает фоновую синхронизацию. push_initial — сразу сохранить базу."""
        self._storage = storage
        self._last_sig = self._signature()
        if push_initial and not self.push_if_changed(force=True):
            self._last_sig = None  # повторим на следующем тике
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="state-sync", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.push_if_changed()
            except Exception:  # поток не должен падать из-за разовых ошибок
                log.exception("Ошибка фоновой синхронизации состояния")

    def stop(self, final_push: bool = True) -> None:
        """Останавливает поток и делает финальную попытку сохранить базу."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=15)
            self._thread = None
        if final_push and self._storage is not None:
            self.push_if_changed()
