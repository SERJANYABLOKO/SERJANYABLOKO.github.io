# -*- coding: utf-8 -*-
"""Хранилище: SQLite (аккаунты, сессии, монеты, ответы, платежи, прогресс курса).

Одна база используется и ботом, и API-сервером сайта.
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import config as cfg

DB_PATH = cfg.DB_FILE

LINK_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # без 0/O/1/I
PBKDF2_ROUNDS = 200_000


class StorageError(Exception):
    """Ошибка бизнес-логики с кодом и текстом для пользователя."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _locked(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


def _hash_password(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ROUNDS).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class UserStats:
    total: int
    correct: int
    streak: int
    best_streak: int

    @property
    def accuracy(self) -> int:
        return round(self.correct * 100 / self.total) if self.total else 0


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER UNIQUE,
    tg_username     TEXT NOT NULL DEFAULT '',
    username        TEXT NOT NULL,
    email           TEXT UNIQUE,
    pass_hash       TEXT,
    salt            TEXT,
    coins           INTEGER NOT NULL DEFAULT 0,
    pro_until       INTEGER NOT NULL DEFAULT 0,
    bonus_streak    INTEGER NOT NULL DEFAULT 0,
    last_bonus_day  TEXT,
    link_code       TEXT,
    link_code_exp   INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL,
    ref_code        TEXT,
    referred_by     INTEGER
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash      TEXT PRIMARY KEY,
    account_id      INTEGER NOT NULL,
    created_at      INTEGER NOT NULL,
    expires_at      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS answers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL,
    topic_id        TEXT NOT NULL,
    correct         INTEGER NOT NULL,
    day             TEXT NOT NULL,
    ts              INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_answers_acc_day ON answers(account_id, day);
CREATE TABLE IF NOT EXISTS payments (
    charge_id       TEXT PRIMARY KEY,
    account_id      INTEGER NOT NULL,
    amount          INTEGER NOT NULL,
    days            INTEGER NOT NULL,
    ts              INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL,
    amount          INTEGER NOT NULL,
    reason          TEXT NOT NULL,
    day             TEXT NOT NULL DEFAULT '',
    ts              INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_acc_day ON transactions(account_id, day);
CREATE TABLE IF NOT EXISTS course_progress (
    account_id      INTEGER NOT NULL,
    lesson_key      TEXT NOT NULL,
    best_score      INTEGER,
    total           INTEGER,
    completed_at    INTEGER NOT NULL,
    PRIMARY KEY (account_id, lesson_key)
);
CREATE TABLE IF NOT EXISTS referrals (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_id           INTEGER NOT NULL,
    referred_id           INTEGER NOT NULL UNIQUE,
    status                TEXT NOT NULL DEFAULT 'pending',
    created_at            INTEGER NOT NULL,
    friend_bonus_days     INTEGER NOT NULL DEFAULT 0,
    referrer_reward_days  INTEGER NOT NULL DEFAULT 0,
    rewarded_at           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id);
CREATE TABLE IF NOT EXISTS pro_grants (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL,
    days        INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    ref_id      INTEGER,
    ts          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pro_grants_acc ON pro_grants(account_id);
"""


class Storage:
    def __init__(self, path: str | Path = DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        # WAL + ожидание блокировки: базу одновременно читают бот и API-сервер
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=10000")
        self._prepare()

    # ------------------------------------------------------------ схема/миграция
    def _prepare(self) -> None:
        tables = {
            r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

        def cols(table: str) -> set[str]:
            return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}

        has_legacy_users = "users" in tables and "accounts" not in tables
        if has_legacy_users:
            self.conn.execute("ALTER TABLE users RENAME TO legacy_users")
        if "answers" in tables and "account_id" not in cols("answers"):
            self.conn.execute("ALTER TABLE answers RENAME TO legacy_answers")
        if "payments" in tables and "account_id" not in cols("payments"):
            self.conn.execute("ALTER TABLE payments RENAME TO legacy_payments")
        self.conn.executescript(SCHEMA)
        # миграция уже существующих баз: колонки реферальной системы
        acct_cols = cols("accounts")
        if "ref_code" not in acct_cols:
            self.conn.execute("ALTER TABLE accounts ADD COLUMN ref_code TEXT")
        if "referred_by" not in acct_cols:
            self.conn.execute("ALTER TABLE accounts ADD COLUMN referred_by INTEGER")
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_ref_code ON accounts(ref_code) "
            "WHERE ref_code IS NOT NULL"
        )
        self.conn.commit()
        if has_legacy_users:
            self._migrate_legacy()

    def _table_exists(self, name: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    def _migrate_legacy(self) -> None:
        """Переносит старую схему (users/answers/payments с user_id) в аккаунты."""
        now = int(time.time())
        mapping: dict[int, int] = {}
        with self.conn:
            for r in self.conn.execute("SELECT * FROM legacy_users ORDER BY user_id").fetchall():
                username = (r["first_name"] or r["username"] or "Друг").strip()[:40] or "Друг"
                cur = self.conn.execute(
                    "INSERT INTO accounts (tg_id, tg_username, username, coins, pro_until, created_at) VALUES (?,?,?,?,?,?)",
                    (int(r["user_id"]), r["username"] or "", username, 0, int(r["pro_until"] or 0),
                     int(r["created_at"] or now)),
                )
                mapping[int(r["user_id"])] = int(cur.lastrowid)
            if self._table_exists("legacy_answers"):
                for r in self.conn.execute("SELECT * FROM legacy_answers ORDER BY id").fetchall():
                    acc = mapping.get(int(r["user_id"]))
                    if acc:
                        self.conn.execute(
                            "INSERT INTO answers (account_id, topic_id, correct, day, ts) VALUES (?,?,?,?,?)",
                            (acc, r["topic_id"], int(r["correct"]), r["day"], int(r["ts"])),
                        )
                self.conn.execute("DROP TABLE legacy_answers")
            if self._table_exists("legacy_payments"):
                for r in self.conn.execute("SELECT * FROM legacy_payments").fetchall():
                    acc = mapping.get(int(r["user_id"]))
                    if acc:
                        self.conn.execute(
                            "INSERT OR IGNORE INTO payments (charge_id, account_id, amount, days, ts) VALUES (?,?,?,?,?)",
                            (r["charge_id"], acc, int(r["amount"]), int(r["days"]), int(r["ts"])),
                        )
                self.conn.execute("DROP TABLE legacy_payments")
            self.conn.execute("DROP TABLE legacy_users")

    # ------------------------------------------------------------------ аккаунты
    @_locked
    def get_account(self, account_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return dict(row) if row else None

    @_locked
    def get_account_by_tg(self, tg_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM accounts WHERE tg_id = ?", (int(tg_id),)).fetchone()
        return dict(row) if row else None

    @_locked
    def get_account_by_token(self, token: str) -> dict | None:
        row = self.conn.execute(
            """SELECT a.* FROM sessions s JOIN accounts a ON a.id = s.account_id
               WHERE s.token_hash = ? AND s.expires_at > ?""",
            (_token_hash(token), int(time.time())),
        ).fetchone()
        return dict(row) if row else None

    @_locked
    def create_tg_account(self, tg_user: dict) -> dict:
        """Находит или создаёт аккаунт для пользователя Telegram."""
        tg_id = int(tg_user["id"])
        tg_username = tg_user.get("username") or ""
        row = self.conn.execute("SELECT * FROM accounts WHERE tg_id = ?", (tg_id,)).fetchone()
        if row:
            if row["tg_username"] != tg_username:
                self.conn.execute("UPDATE accounts SET tg_username = ? WHERE id = ?", (tg_username, row["id"]))
                self.conn.commit()
                row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (row["id"],)).fetchone()
            return dict(row)
        username = (tg_user.get("first_name") or tg_username or "Друг").strip()[:40] or "Друг"
        cur = self.conn.execute(
            "INSERT INTO accounts (tg_id, tg_username, username, created_at) VALUES (?,?,?,?)",
            (tg_id, tg_username, username, int(time.time())),
        )
        self.conn.commit()
        return self.get_account(int(cur.lastrowid))  # type: ignore[return-value]

    def _email_busy(self, email: str) -> bool:
        low = email.casefold()
        return any(
            (r["email"] or "").casefold() == low
            for r in self.conn.execute("SELECT email FROM accounts WHERE email IS NOT NULL").fetchall()
        )

    def _username_busy(self, username: str) -> bool:
        low = username.casefold()
        return any(
            (r["username"] or "").casefold() == low
            for r in self.conn.execute("SELECT username FROM accounts").fetchall()
        )

    @_locked
    def register_account(self, username: str, email: str, password: str) -> dict:
        username = username.strip()
        email = email.strip().lower()
        if self._email_busy(email):
            raise StorageError("email_taken", "Этот email уже зарегистрирован. Войди в аккаунт.")
        if self._username_busy(username):
            raise StorageError("username_taken", "Это имя уже занято. Придумай другое.")
        salt = secrets.token_hex(16)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO accounts (username, email, pass_hash, salt, created_at) VALUES (?,?,?,?,?)",
                (username, email, _hash_password(password, salt), salt, int(time.time())),
            )
        return self.get_account(int(cur.lastrowid))  # type: ignore[return-value]

    @_locked
    def verify_login(self, login: str, password: str) -> dict | None:
        login = login.strip().lower()
        row = self.conn.execute(
            "SELECT * FROM accounts WHERE lower(email) = ? OR lower(username) = ? ORDER BY id LIMIT 1",
            (login, login),
        ).fetchone()
        if not row or not row["pass_hash"] or not row["salt"]:
            return None
        if not hmac.compare_digest(_hash_password(password, row["salt"]), row["pass_hash"]):
            return None
        return dict(row)

    # ------------------------------------------------------------------ сессии
    @_locked
    def create_session(self, account_id: int) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.conn:
            self.conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self.conn.execute(
                "INSERT INTO sessions (token_hash, account_id, created_at, expires_at) VALUES (?,?,?,?)",
                (_token_hash(token), account_id, now, now + cfg.SESSION_TTL_DAYS * 86400),
            )
        return token

    @_locked
    def delete_session(self, token: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))

    # ------------------------------------------------------------------ монеты
    def _add_coins_tx(self, account_id: int, amount: int, reason: str, day: str, ts: int | None = None) -> None:
        self.conn.execute("UPDATE accounts SET coins = coins + ? WHERE id = ?", (amount, account_id))
        self.conn.execute(
            "INSERT INTO transactions (account_id, amount, reason, day, ts) VALUES (?,?,?,?,?)",
            (account_id, amount, reason, day, ts if ts is not None else int(time.time())),
        )

    @_locked
    def credit_coins(self, account_id: int, amount: int, reason: str, day: str | None = None) -> int:
        day = day or cfg.today_local().isoformat()
        with self.conn:
            self._add_coins_tx(account_id, amount, reason, day)
        row = self.conn.execute("SELECT coins FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return int(row["coins"]) if row else 0

    @_locked
    def reward_correct_answer(self, account_id: int, day: str | None = None) -> int:
        """Начисляет монеты за верный ответ с учётом дневного лимита. Возвращает, сколько начислено."""
        day = day or cfg.today_local().isoformat()
        with self.conn:
            earned = self.conn.execute(
                "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions WHERE account_id = ? AND day = ? AND reason = 'correct_answer'",
                (account_id, day),
            ).fetchone()["s"]
            allowed = max(0, min(cfg.COIN_PER_CORRECT, cfg.DAILY_COIN_CAP - int(earned)))
            if allowed > 0:
                self._add_coins_tx(account_id, allowed, "correct_answer", day)
        return allowed

    @_locked
    def claim_daily_bonus(self, account_id: int, day: str | None = None, yesterday: str | None = None) -> dict:
        today = cfg.today_local()
        day = day or today.isoformat()
        yesterday = yesterday or (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        with self.conn:
            row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise StorageError("not_found", "Аккаунт не найден.")
            if row["last_bonus_day"] == day:
                return {"claimed": False, "amount": 0, "streak": int(row["bonus_streak"]), "balance": int(row["coins"])}
            streak = int(row["bonus_streak"]) + 1 if row["last_bonus_day"] == yesterday else 1
            amount = cfg.DAILY_BASE + min(streak - 1, cfg.DAILY_STREAK_CAP) * cfg.DAILY_STEP
            self.conn.execute(
                "UPDATE accounts SET bonus_streak = ?, last_bonus_day = ? WHERE id = ?",
                (streak, day, account_id),
            )
            self._add_coins_tx(account_id, amount, "daily_bonus", day)
        return {"claimed": True, "amount": amount, "streak": streak, "balance": int(row["coins"]) + amount}

    @_locked
    def purchase_course_coins(self, account_id: int, day: str | None = None) -> dict:
        """Открывает курс навсегда за монеты. Возвращает обновлённый аккаунт."""
        day = day or cfg.today_local().isoformat()
        with self.conn:
            row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise StorageError("not_found", "Аккаунт не найден.")
            now = int(time.time())
            if int(row["pro_until"]) > now:
                raise StorageError("already_unlocked", "Курс уже открыт — покупать второй раз не нужно.")
            price = cfg.COURSE_PRICE_COINS
            if int(row["coins"]) < price:
                raise StorageError("not_enough_coins", f"Не хватает {price - int(row['coins'])} монет до {price}.")
            self.conn.execute(
                "UPDATE accounts SET coins = coins - ?, pro_until = ? WHERE id = ?",
                (price, now + cfg.COURSE_DAYS * 86400, account_id),
            )
            self.conn.execute(
                "INSERT INTO transactions (account_id, amount, reason, day, ts) VALUES (?,?,?,?,?)",
                (account_id, -price, "course_purchase", day, now),
            )
        return self.get_account(account_id)  # type: ignore[return-value]

    @_locked
    def extend_pro(self, account_id: int, days: int, charge_id: str, amount: int) -> tuple[int, bool]:
        """Продлевает Pro (Stars). Идемпотентно по charge_id. Возвращает (pro_until, новая ли оплата)."""
        now = int(time.time())
        with self.conn:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO payments (charge_id, account_id, amount, days, ts) VALUES (?,?,?,?,?)",
                (charge_id, account_id, amount, days, now),
            )
            is_new = cur.rowcount == 1
            if not is_new:
                return self.pro_until(account_id), False
            row = self.conn.execute("SELECT pro_until FROM accounts WHERE id = ?", (account_id,)).fetchone()
            until = max(now, int(row["pro_until"]) if row else 0) + days * 86400
            self.conn.execute("UPDATE accounts SET pro_until = ? WHERE id = ?", (until, account_id))
        return until, True

    @_locked
    def pro_until(self, account_id: int) -> int:
        row = self.conn.execute("SELECT pro_until FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return int(row["pro_until"]) if row else 0

    @_locked
    def is_pro(self, account_id: int, now: float | None = None) -> bool:
        return self.pro_until(account_id) > (now if now is not None else time.time())

    # ------------------------------------------------------------- привязка TG
    @_locked
    def create_link_code(self, account_id: int) -> dict:
        row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise StorageError("not_found", "Аккаунт не найден.")
        if row["tg_id"] is not None:
            raise StorageError("already_linked", "Telegram уже привязан к этому аккаунту.")
        now = int(time.time())
        code = ""
        for _ in range(20):
            candidate = "".join(secrets.choice(LINK_CODE_ALPHABET) for _ in range(6))
            busy = self.conn.execute(
                "SELECT 1 FROM accounts WHERE link_code = ? AND link_code_exp > ?", (candidate, now)
            ).fetchone()
            if not busy:
                code = candidate
                break
        if not code:
            raise StorageError("busy", "Не удалось создать код, попробуй ещё раз.")
        expires_at = now + cfg.LINK_CODE_TTL
        with self.conn:
            self.conn.execute(
                "UPDATE accounts SET link_code = ?, link_code_exp = ? WHERE id = ?",
                (code, expires_at, account_id),
            )
        return {"code": code, "expires_at": expires_at, "ttl": cfg.LINK_CODE_TTL}

    @_locked
    def link_telegram_by_code(self, tg_account_id: int, code: str) -> dict:
        """Привязывает Telegram-аккаунт к аккаунту сайта по коду.

        Telegram-аккаунт (если он ещё не был привязан к сайту) объединяется с аккаунтом сайта:
        монеты, Pro, ответы, платежи и серия бонусов переносятся, начисляется бонус за привязку.
        """
        code = (code or "").strip().upper()
        now = int(time.time())
        with self.conn:
            tg = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (tg_account_id,)).fetchone()
            if not tg:
                raise StorageError("bad_code", "Аккаунт не найден.")
            target = self.conn.execute(
                "SELECT * FROM accounts WHERE link_code = ? ORDER BY link_code_exp DESC LIMIT 1", (code,)
            ).fetchone() if code else None
            if not target or int(target["link_code_exp"] or 0) < now:
                raise StorageError(
                    "bad_code",
                    "Код не найден или уже истёк. Получи новый код на сайте: «Кошелёк» → «Связать Telegram».",
                )
            if target["id"] == tg["id"]:
                self.conn.execute("UPDATE accounts SET link_code = NULL, link_code_exp = 0 WHERE id = ?", (tg["id"],))
                return dict(tg)
            if target["tg_id"] is not None:
                raise StorageError("code_used", "Этот аккаунт сайта уже привязан к другому Telegram.")
            if tg["email"] is not None:
                raise StorageError(
                    "tg_already_linked",
                    f"Этот Telegram уже привязан к аккаунту «{tg['username']}». Один Telegram — один аккаунт сайта.",
                )

            tid, gid = int(target["id"]), int(tg["id"])
            # Переносим историю Telegram-аккаунта в аккаунт сайта
            self.conn.execute("UPDATE answers SET account_id = ? WHERE account_id = ?", (tid, gid))
            self.conn.execute("UPDATE payments SET account_id = ? WHERE account_id = ?", (tid, gid))
            self.conn.execute("UPDATE transactions SET account_id = ? WHERE account_id = ?", (tid, gid))
            self.conn.execute(
                "INSERT OR IGNORE INTO course_progress (account_id, lesson_key, best_score, total, completed_at) "
                "SELECT ?, lesson_key, best_score, total, completed_at FROM course_progress WHERE account_id = ?",
                (tid, gid),
            )
            self.conn.execute("DELETE FROM course_progress WHERE account_id = ?", (gid,))
            # Реферальные связи и бонусы Pro переносим на аккаунт сайта
            self.conn.execute("UPDATE pro_grants SET account_id = ? WHERE account_id = ?", (tid, gid))
            self.conn.execute("UPDATE referrals SET referrer_id = ? WHERE referrer_id = ?", (tid, gid))
            has_tid_ref = self.conn.execute("SELECT 1 FROM referrals WHERE referred_id = ?", (tid,)).fetchone()
            has_gid_ref = self.conn.execute("SELECT 1 FROM referrals WHERE referred_id = ?", (gid,)).fetchone()
            if has_gid_ref and not has_tid_ref:
                self.conn.execute("UPDATE referrals SET referred_id = ? WHERE referred_id = ?", (tid, gid))
            elif has_gid_ref:
                self.conn.execute("DELETE FROM referrals WHERE referred_id = ?", (gid,))

            last_bonus_day, bonus_streak = target["last_bonus_day"], int(target["bonus_streak"])
            if (tg["last_bonus_day"] or "") > (last_bonus_day or ""):
                last_bonus_day, bonus_streak = tg["last_bonus_day"], int(tg["bonus_streak"])

            # Бонус за привязку начислим ниже через _add_coins_tx (он же пишет в историю)
            coins = int(target["coins"]) + int(tg["coins"])
            pro_until = max(int(target["pro_until"]), int(tg["pro_until"]))
            ref_code = target["ref_code"] or tg["ref_code"]
            referred_by = target["referred_by"] if target["referred_by"] is not None else tg["referred_by"]
            # Освобождаем tg_id и ref_code у старого аккаунта, затем отдаём их аккаунту сайта
            self.conn.execute("UPDATE accounts SET tg_id = NULL, ref_code = NULL WHERE id = ?", (gid,))
            self.conn.execute(
                """UPDATE accounts SET tg_id = ?, tg_username = ?, coins = ?, pro_until = ?,
                       bonus_streak = ?, last_bonus_day = ?, link_code = NULL, link_code_exp = 0,
                       ref_code = ?, referred_by = ?
                   WHERE id = ?""",
                (int(tg["tg_id"]), tg["tg_username"], coins, pro_until, bonus_streak, last_bonus_day,
                 ref_code, referred_by, tid),
            )
            self.conn.execute("DELETE FROM accounts WHERE id = ?", (gid,))
            self._add_coins_tx(tid, cfg.LINK_BONUS, "link_bonus", cfg.today_local().isoformat(), now)
        return self.get_account(tid)  # type: ignore[return-value]

    # ------------------------------------------------------------- рефералы
    def _new_ref_code(self) -> str:
        for _ in range(30):
            code = "".join(secrets.choice(LINK_CODE_ALPHABET) for _ in range(cfg.REF_CODE_LENGTH))
            if not self.conn.execute("SELECT 1 FROM accounts WHERE ref_code = ?", (code,)).fetchone():
                return code
        raise StorageError("busy", "Не удалось создать реферальный код, попробуй ещё раз.")

    @_locked
    def get_ref_code(self, account_id: int) -> str:
        """Личный реферальный код аккаунта (создаётся при первом обращении)."""
        row = self.conn.execute("SELECT ref_code FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise StorageError("not_found", "Аккаунт не найден.")
        if row["ref_code"]:
            return row["ref_code"]
        with self.conn:
            for _ in range(5):
                code = self._new_ref_code()
                cur = self.conn.execute(
                    "UPDATE accounts SET ref_code = ? WHERE id = ? AND ref_code IS NULL", (code, account_id)
                )
                if cur.rowcount == 1:
                    return code
            row = self.conn.execute("SELECT ref_code FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row and row["ref_code"]:
            return row["ref_code"]
        raise StorageError("busy", "Не удалось создать реферальный код, попробуй ещё раз.")

    @_locked
    def get_account_by_ref_code(self, code: str) -> dict | None:
        code = (code or "").strip().upper()
        if not code:
            return None
        row = self.conn.execute("SELECT * FROM accounts WHERE ref_code = ?", (code,)).fetchone()
        return dict(row) if row else None

    @_locked
    def attach_referral(self, referred_id: int, ref_code: str, friend_days: int | None = None) -> dict:
        """Привязывает нового пользователя к пригласившему и сразу даёт другу дни Pro.

        Статусы результата:
          attached  — привязка создана, другу начислены дни Pro;
          self      — пользователь перешёл по собственной ссылке;
          already   — пользователь уже был приглашён ранее;
          bad_code  — код не найден;
          not_found — аккаунт не найден.
        """
        friend_days = cfg.REF_DAYS_FRIEND if friend_days is None else int(friend_days)
        code = (ref_code or "").strip().upper()
        now = int(time.time())
        with self.conn:
            referred = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (referred_id,)).fetchone()
            if not referred:
                return {"status": "not_found", "referrer": None, "friend_days": 0, "pro_until": 0}
            referrer = (
                self.conn.execute("SELECT * FROM accounts WHERE ref_code = ?", (code,)).fetchone()
                if code else None
            )
            if not referrer:
                return {"status": "bad_code", "referrer": None, "friend_days": 0, "pro_until": 0}
            if int(referrer["id"]) == int(referred_id):
                return {"status": "self", "referrer": dict(referrer), "friend_days": 0,
                        "pro_until": int(referred["pro_until"] or 0)}
            busy = self.conn.execute("SELECT 1 FROM referrals WHERE referred_id = ?", (referred_id,)).fetchone()
            if busy or referred["referred_by"] is not None:
                return {"status": "already", "referrer": dict(referrer), "friend_days": 0,
                        "pro_until": int(referred["pro_until"] or 0)}
            cur = self.conn.execute(
                "INSERT INTO referrals (referrer_id, referred_id, status, created_at, friend_bonus_days) "
                "VALUES (?, ?, 'pending', ?, ?)",
                (int(referrer["id"]), referred_id, now, friend_days),
            )
            referral_id = int(cur.lastrowid)
            until = max(now, int(referred["pro_until"] or 0)) + friend_days * 86400
            self.conn.execute(
                "UPDATE accounts SET pro_until = ?, referred_by = ? WHERE id = ?",
                (until, int(referrer["id"]), referred_id),
            )
            self.conn.execute(
                "INSERT INTO pro_grants (account_id, days, reason, ref_id, ts) VALUES (?, ?, 'ref_friend', ?, ?)",
                (referred_id, friend_days, referral_id, now),
            )
        return {"status": "attached", "referrer": dict(referrer), "referral_id": referral_id,
                "friend_days": friend_days, "pro_until": until}

    @_locked
    def reward_referrer_on_round(self, referred_id: int, reward_days: int | None = None) -> dict | None:
        """Начисляет пригласившему дни Pro, когда приглашённый завершил первый раунд.

        Срабатывает один раз для каждого приглашённого. Возвращает данные о начислении или None.
        """
        reward_days = cfg.REF_DAYS_REFERRER if reward_days is None else int(reward_days)
        now = int(time.time())
        with self.conn:
            row = self.conn.execute(
                "SELECT * FROM referrals WHERE referred_id = ? AND status = 'pending'", (referred_id,)
            ).fetchone()
            if not row:
                return None
            cur = self.conn.execute(
                "UPDATE referrals SET status = 'rewarded', rewarded_at = ?, referrer_reward_days = ? "
                "WHERE id = ? AND status = 'pending'",
                (now, reward_days, int(row["id"])),
            )
            if cur.rowcount != 1:
                return None
            referrer = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (row["referrer_id"],)).fetchone()
            if not referrer:
                return None
            until = max(now, int(referrer["pro_until"] or 0)) + reward_days * 86400
            self.conn.execute("UPDATE accounts SET pro_until = ? WHERE id = ?", (until, int(referrer["id"])))
            self.conn.execute(
                "INSERT INTO pro_grants (account_id, days, reason, ref_id, ts) VALUES (?, ?, 'ref_referrer', ?, ?)",
                (int(referrer["id"]), reward_days, int(row["id"]), now),
            )
        return {"referral_id": int(row["id"]), "referrer": dict(referrer), "days": reward_days, "pro_until": until}

    @_locked
    def referral_stats(self, account_id: int) -> dict:
        rows = self.conn.execute(
            "SELECT r.*, a.username AS referred_name FROM referrals r "
            "LEFT JOIN accounts a ON a.id = r.referred_id WHERE r.referrer_id = ? ORDER BY r.id DESC",
            (account_id,),
        ).fetchall()
        rewarded = [r for r in rows if r["status"] == "rewarded"]
        recent = [
            {
                "name": r["referred_name"] or "Друг",
                "status": r["status"],
                "created_at": int(r["created_at"]),
                "days": int(r["referrer_reward_days"] or 0),
            }
            for r in rows[:5]
        ]
        return {
            "total": len(rows),
            "rewarded": len(rewarded),
            "pending": len(rows) - len(rewarded),
            "days_earned": sum(int(r["referrer_reward_days"] or 0) for r in rewarded),
            "days_gifted": sum(int(r["friend_bonus_days"] or 0) for r in rows),
            "recent": recent,
        }

    # ------------------------------------------------------------- транзакции
    @_locked
    def transactions(self, account_id: int, limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            "SELECT amount, reason, day, ts FROM transactions WHERE account_id = ? ORDER BY ts DESC, id DESC LIMIT ?",
            (account_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ ответы
    @_locked
    def record_answer(self, account_id: int, topic_id: str, correct: bool, day: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO answers (account_id, topic_id, correct, day, ts) VALUES (?,?,?,?,?)",
                (account_id, topic_id, int(correct), day, int(time.time())),
            )

    @_locked
    def answers_today(self, account_id: int, day: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM answers WHERE account_id = ? AND day = ?", (account_id, day)
        ).fetchone()
        return int(row["n"])

    @_locked
    def stats(self, account_id: int, today: date) -> UserStats:
        row = self.conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(correct), 0) AS correct FROM answers WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        days = [
            r["day"]
            for r in self.conn.execute(
                "SELECT DISTINCT day FROM answers WHERE account_id = ? ORDER BY day", (account_id,)
            ).fetchall()
        ]
        return UserStats(
            total=int(row["total"]),
            correct=int(row["correct"]),
            streak=_current_streak(days, today),
            best_streak=_best_streak(days),
        )

    # ------------------------------------------------------------- прогресс курса
    @_locked
    def save_progress(self, account_id: int, lesson_key: str, best_score: int | None,
                      total: int | None, ts: int | None = None) -> dict:
        now = int(ts if ts is not None else time.time())
        with self.conn:
            row = self.conn.execute(
                "SELECT * FROM course_progress WHERE account_id = ? AND lesson_key = ?",
                (account_id, lesson_key),
            ).fetchone()
            if row:
                prev_best = row["best_score"]
                if best_score is None:
                    new_best = prev_best
                elif prev_best is None:
                    new_best = best_score
                else:
                    new_best = max(int(prev_best), int(best_score))
                new_total = total if total is not None else row["total"]
                self.conn.execute(
                    "UPDATE course_progress SET best_score = ?, total = ?, completed_at = ? WHERE account_id = ? AND lesson_key = ?",
                    (new_best, new_total, now, account_id, lesson_key),
                )
            else:
                self.conn.execute(
                    "INSERT INTO course_progress (account_id, lesson_key, best_score, total, completed_at) VALUES (?,?,?,?,?)",
                    (account_id, lesson_key, best_score, total, now),
                )
        return self.progress_for(account_id, lesson_key)  # type: ignore[return-value]

    @_locked
    def progress_for(self, account_id: int, lesson_key: str | None = None) -> dict:
        if lesson_key is not None:
            row = self.conn.execute(
                "SELECT best_score, total, completed_at FROM course_progress WHERE account_id = ? AND lesson_key = ?",
                (account_id, lesson_key),
            ).fetchone()
            return dict(row) if row else {}
        rows = self.conn.execute(
            "SELECT lesson_key, best_score, total, completed_at FROM course_progress WHERE account_id = ?",
            (account_id,),
        ).fetchall()
        return {
            r["lesson_key"]: {
                "best_score": r["best_score"], "total": r["total"], "completed_at": r["completed_at"],
            }
            for r in rows
        }

    # ------------------------------------------------------------ админ-статистика
    @_locked
    def admin_stats(self) -> dict:
        now = int(time.time())
        accounts = self.conn.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()["n"]
        linked = self.conn.execute(
            "SELECT COUNT(*) AS n FROM accounts WHERE tg_id IS NOT NULL AND email IS NOT NULL"
        ).fetchone()["n"]
        pro = self.conn.execute("SELECT COUNT(*) AS n FROM accounts WHERE pro_until > ?", (now,)).fetchone()["n"]
        answers = self.conn.execute("SELECT COUNT(*) AS n FROM answers").fetchone()["n"]
        pay = self.conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS stars FROM payments").fetchone()
        active = self.conn.execute(
            "SELECT COUNT(DISTINCT account_id) AS n FROM answers WHERE ts > ?", (now - 86400,)
        ).fetchone()["n"]
        coins = self.conn.execute("SELECT COALESCE(SUM(coins), 0) AS n FROM accounts").fetchone()["n"]
        ref = self.conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(status = 'rewarded'), 0) AS rewarded FROM referrals"
        ).fetchone()
        ref_days = self.conn.execute(
            "SELECT COALESCE(SUM(days), 0) AS n FROM pro_grants WHERE reason IN ('ref_friend', 'ref_referrer')"
        ).fetchone()["n"]
        return {
            "accounts": int(accounts),
            "linked": int(linked),
            "pro": int(pro),
            "answers": int(answers),
            "payments": int(pay["n"]),
            "stars": int(pay["stars"]),
            "active_24h": int(active),
            "coins_in_circulation": int(coins),
            "referrals_total": int(ref["total"]),
            "referrals_rewarded": int(ref["rewarded"]),
            "ref_pro_days": int(ref_days),
        }


def _current_streak(days: list[str], today: date) -> int:
    s = set(days)
    cur = today if today.isoformat() in s else today - timedelta(days=1)
    n = 0
    while cur.isoformat() in s:
        n += 1
        cur -= timedelta(days=1)
    return n


def _best_streak(days: list[str]) -> int:
    best = run = 0
    prev: date | None = None
    for d in days:
        cur = date.fromisoformat(d)
        if prev is not None and cur - prev == timedelta(days=1):
            run += 1
        else:
            run = 1
        best = max(best, run)
        prev = cur
    return best


if __name__ == "__main__":
    # Самопроверка: python storage.py
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        st = Storage(Path(tmp) / "test.db")
        try:
            tg = st.create_tg_account({"id": 5001, "first_name": "Тест", "username": "tester"})
            assert tg["tg_id"] == 5001 and tg["coins"] == 0
            # бонус дня и серия
            b1 = st.claim_daily_bonus(tg["id"], "2026-01-10", "2026-01-09")
            assert b1["claimed"] and b1["amount"] == cfg.DAILY_BASE and b1["streak"] == 1, b1
            b2 = st.claim_daily_bonus(tg["id"], "2026-01-10", "2026-01-09")
            assert not b2["claimed"] and b2["balance"] == b1["balance"], b2
            b3 = st.claim_daily_bonus(tg["id"], "2026-01-11", "2026-01-10")
            assert b3["amount"] == cfg.DAILY_BASE + cfg.DAILY_STEP and b3["streak"] == 2, b3
            # монеты за ответы с дневным лимитом
            for _ in range(cfg.DAILY_COIN_CAP + 5):
                st.reward_correct_answer(tg["id"], "2026-01-11")
            tx = st.transactions(tg["id"], 100)
            assert sum(t["amount"] for t in tx if t["reason"] == "correct_answer") == cfg.DAILY_COIN_CAP
            # регистрация веб-аккаунта и логин
            web = st.register_account("leo", "leo@example.com", "secret12")
            assert st.verify_login("leo@example.com", "secret12")["id"] == web["id"]
            assert st.verify_login("LEO", "secret12")["id"] == web["id"]
            assert st.verify_login("leo", "wrong") is None
            tok = st.create_session(web["id"])
            assert st.get_account_by_token(tok)["id"] == web["id"]
            # привязка Telegram к аккаунту сайта
            link = st.create_link_code(web["id"])
            balance_before = st.get_account(tg["id"])["coins"]
            merged = st.link_telegram_by_code(tg["id"], link["code"].lower())
            assert merged["id"] == web["id"] and merged["tg_id"] == 5001
            assert merged["coins"] == balance_before + cfg.LINK_BONUS, merged
            assert st.get_account(tg["id"]) is None
            assert st.create_tg_account({"id": 5001, "first_name": "Тест", "username": "tester"})["id"] == web["id"]
            # покупка курса за монеты
            need = cfg.COURSE_PRICE_COINS - st.get_account(web["id"])["coins"]
            if need > 10:
                st.credit_coins(web["id"], need - 10, "test")
            try:
                st.purchase_course_coins(web["id"])
                raise AssertionError("должно было не хватить монет")
            except StorageError as e:
                assert e.code == "not_enough_coins"
            st.credit_coins(web["id"], 10, "test")
            st.purchase_course_coins(web["id"])
            assert st.is_pro(web["id"]) and st.get_account(web["id"])["coins"] == 0
            # платежи Stars идемпотентны
            until, new = st.extend_pro(web["id"], 30, "ch-1", 199)
            assert new
            assert st.extend_pro(web["id"], 30, "ch-1", 199) == (until, False)
            # прогресс курса
            st.save_progress(web["id"], "t_present-simple", 3, 4)
            st.save_progress(web["id"], "t_present-simple", 4, 4)
            prog = st.progress_for(web["id"])
            assert prog["t_present-simple"]["best_score"] == 4

            # реферальная система: +3 дня другу сразу, +5 дней пригласившему после первого раунда
            inviter = st.create_tg_account({"id": 7001, "first_name": "Аня", "username": "anya"})
            code = st.get_ref_code(inviter["id"])
            assert st.get_ref_code(inviter["id"]) == code and len(code) == cfg.REF_CODE_LENGTH
            friend = st.create_tg_account({"id": 7002, "first_name": "Боря", "username": "borya"})
            now = int(time.time())
            self_res = st.attach_referral(inviter["id"], code)
            assert self_res["status"] == "self", self_res
            bad_res = st.attach_referral(friend["id"], "ZZZZZZZ")
            assert bad_res["status"] == "bad_code", bad_res
            res = st.attach_referral(friend["id"], code.lower())
            assert res["status"] == "attached" and res["friend_days"] == cfg.REF_DAYS_FRIEND == 3, res
            assert abs(st.pro_until(friend["id"]) - (now + 3 * 86400)) < 60
            assert st.pro_until(inviter["id"]) == 0
            assert st.attach_referral(friend["id"], code)["status"] == "already"
            assert st.referral_stats(inviter["id"])["pending"] == 1
            inviter_until_before = st.pro_until(inviter["id"])
            rw = st.reward_referrer_on_round(friend["id"])
            assert rw and rw["days"] == cfg.REF_DAYS_REFERRER == 5, rw
            assert abs(st.pro_until(inviter["id"]) - (max(now, inviter_until_before) + 5 * 86400)) < 5
            assert st.reward_referrer_on_round(friend["id"]) is None  # повторно не начисляется
            st_ref = st.referral_stats(inviter["id"])
            assert st_ref["rewarded"] == 1 and st_ref["pending"] == 0 and st_ref["days_earned"] == 5, st_ref
            assert st_ref["days_gifted"] == 3 and st_ref["recent"][0]["name"] == "Боря", st_ref

            # привязка Telegram к аккаунту сайта сохраняет реферальную связь
            inviter2 = st.create_tg_account({"id": 7003, "first_name": "Ваня", "username": "vanya"})
            inviter2_code = st.get_ref_code(inviter2["id"])
            friend2 = st.create_tg_account({"id": 7004, "first_name": "Гена", "username": "gena"})
            assert st.attach_referral(friend2["id"], inviter2_code)["status"] == "attached"
            site_acc = st.register_account("gena_site", "gena@example.com", "secret12")
            merged2 = st.link_telegram_by_code(friend2["id"], st.create_link_code(site_acc["id"])["code"])
            assert merged2["id"] == site_acc["id"] and merged2["referred_by"] == inviter2["id"], merged2
            assert st.reward_referrer_on_round(merged2["id"]) is not None
            assert st.referral_stats(inviter2["id"])["rewarded"] == 1
            stats_ref = st.admin_stats()
            assert stats_ref["referrals_total"] == 2 and stats_ref["referrals_rewarded"] == 2, stats_ref
            assert stats_ref["ref_pro_days"] == 16, stats_ref  # 3+5 + 3+5
            print("storage.py: OK", st.admin_stats())
        finally:
            st.conn.close()
