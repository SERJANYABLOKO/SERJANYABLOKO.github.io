# -*- coding: utf-8 -*-
"""Веб-API и локальный сервер сайта English Trainer.

Один процесс обслуживает и сайт (папка docs/), и API для аккаунтов, монет и курса.
База данных — та же, что у бота (data/bot.db), поэтому аккаунты, монеты, курс и
прогресс общие для сайта и Telegram-бота.

Запуск:
    python api.py                      # http://127.0.0.1:8787 — сайт + API
    python api.py --port 9000 --host 0.0.0.0
    python api.py --no-static          # только API (для отдельного хостинга)

Только стандартная библиотека Python 3.10+.

API (JSON): успех — {"ok": true, "data": ...}, ошибка — {"ok": false, "error": {"code", "message"}}.
Авторизация — заголовок Authorization: Bearer <token> (токен выдаётся при регистрации/входе).

    GET  /api/health
    GET  /api/config
    GET  /api/course
    GET  /api/lessons/<key>
    POST /api/lessons/<key>/complete      {"answers": [номер, ...]}
    POST /api/auth/register               {"username", "email", "password"}
    POST /api/auth/login                  {"login", "password"}
    POST /api/auth/logout
    GET  /api/me
    GET  /api/wallet
    POST /api/bonus/claim
    POST /api/link/code
    POST /api/course/buy
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config as cfg
from content import Content
from course import all_lessons, build_course, lesson_content, lesson_map
from storage import Storage, StorageError

log = logging.getLogger("english-api")

USERNAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9_]{3,20}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

MAX_BODY_BYTES = 64 * 1024

# Коды ошибок Storage → HTTP-статусы
STORAGE_STATUS = {
    "not_found": 404,
    "bad_code": 400,
    "not_enough_coins": 400,
    "email_taken": 409,
    "username_taken": 409,
    "already_unlocked": 409,
    "already_linked": 409,
    "code_used": 409,
    "tg_already_linked": 409,
    "busy": 503,
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# ============================== приложение ==============================
class App:
    """Состояние API: контент, курс и общее хранилище."""

    def __init__(self, db_path: str | Path | None = None, content: Content | None = None):
        self.content = content or Content()
        self.storage = Storage(db_path or cfg.DB_FILE)
        self.modules = build_course(self.content)
        self.lessons = lesson_map(self.modules)
        self.module_by_id = {m.id: m for m in self.modules}

    def close(self) -> None:
        self.storage.conn.close()


def bot_configured() -> bool:
    return cfg.BOT_USERNAME not in ("", "your_bot")


def bot_url() -> str:
    return f"https://t.me/{cfg.BOT_USERNAME}" if bot_configured() else ""


def lesson_meta(app: App, lesson) -> dict:
    m = app.module_by_id[lesson.module_id]
    return {
        "key": lesson.key,
        "kind": lesson.kind,
        "ref": lesson.ref,
        "module_id": lesson.module_id,
        "module_title": m.title,
        "title": lesson.title,
        "subtitle": lesson.subtitle,
        "minutes": lesson.minutes,
        "free": lesson.free,
    }


def course_overview(app: App) -> dict:
    return {
        "modules": [
            {
                "id": m.id,
                "title": m.title,
                "subtitle": m.subtitle,
                "lessons": [lesson_meta(app, lesson) for lesson in m.lessons],
            }
            for m in app.modules
        ],
        "lessons_total": len(app.lessons),
        "free_lessons_count": sum(1 for lesson in app.lessons.values() if lesson.free),
        "free_lessons": [key for key, lesson in app.lessons.items() if lesson.free],
    }


def public_config(app: App) -> dict:
    return {
        "site": {
            "bot_username": cfg.BOT_USERNAME,
            "bot_url": bot_url(),
            "bot_configured": bot_configured(),
        },
        "economy": {
            "course_price_coins": cfg.COURSE_PRICE_COINS,
            "pro_price_stars": cfg.PRO_PRICE_STARS,
            "pro_days": cfg.PRO_DAYS,
            "link_bonus": cfg.LINK_BONUS,
            "daily_base": cfg.DAILY_BASE,
            "daily_step": cfg.DAILY_STEP,
            "daily_streak_cap": cfg.DAILY_STREAK_CAP,
            "max_daily_bonus": cfg.MAX_DAILY_BONUS,
            "coin_per_correct": cfg.COIN_PER_CORRECT,
            "daily_coin_cap": cfg.DAILY_COIN_CAP,
            "free_daily_questions": cfg.FREE_DAILY,
            "link_code_ttl": cfg.LINK_CODE_TTL,
        },
        "course": course_overview(app),
    }


def account_public(app: App, acct: dict) -> dict:
    """Безопасное представление аккаунта для клиента (без хешей паролей и т.п.)."""
    aid = int(acct["id"])
    now = int(time.time())
    pro_until = int(acct["pro_until"] or 0)
    pro_active = pro_until > now
    bi = cfg.bonus_info(acct)
    stats = app.storage.stats(aid, cfg.today_local())
    progress = app.storage.progress_for(aid)
    pending_link = None
    if acct.get("link_code") and int(acct.get("link_code_exp") or 0) > now:
        pending_link = {"code": acct["link_code"], "expires_at": int(acct["link_code_exp"])}
    return {
        "id": aid,
        "username": acct["username"],
        "email": acct["email"],
        "tg_username": acct["tg_username"] or None,
        "telegram_linked": acct["tg_id"] is not None,
        "coins": int(acct["coins"]),
        "pro": pro_active,
        "pro_until": pro_until if pro_active else None,
        "pro_until_ts": pro_until,
        "bonus": {
            "available": bi["available"],
            "claimed_today": bi["claimed_today"],
            "amount": bi["amount"],
            "streak": bi["streak"],
            "next_streak": bi["next_streak"],
            "max_amount": cfg.MAX_DAILY_BONUS,
        },
        "stats": {
            "total": stats.total,
            "correct": stats.correct,
            "accuracy": stats.accuracy,
            "streak": stats.streak,
            "best_streak": stats.best_streak,
        },
        "progress": progress,
        "progress_summary": {"completed": len(progress), "total": len(app.lessons)},
        "pending_link": pending_link,
        "created_at": int(acct["created_at"]),
    }


# ============================== бизнес-логика API ==============================
def _optional_account(app: App, token: str | None) -> dict | None:
    if not token:
        return None
    return app.storage.get_account_by_token(token)


def _require_account(app: App, token: str | None) -> dict:
    acct = _optional_account(app, token)
    if not acct:
        raise ApiError(401, "unauthorized", "Нужно войти в аккаунт.")
    return acct


def _str(body: dict, key: str) -> str:
    val = body.get(key)
    return val if isinstance(val, str) else ""


def _register(app: App, body: dict) -> dict:
    username = _str(body, "username").strip()
    email = _str(body, "email").strip().lower()
    password = _str(body, "password")
    if not USERNAME_RE.match(username):
        raise ApiError(400, "invalid_username", "Имя: 3–20 символов — буквы, цифры или подчёркивание.")
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise ApiError(400, "invalid_email", "Укажи корректный email.")
    if not 8 <= len(password) <= 100:
        raise ApiError(400, "weak_password", "Пароль должен быть от 8 до 100 символов.")
    acct = app.storage.register_account(username, email, password)
    token = app.storage.create_session(acct["id"])
    return {"token": token, "account": account_public(app, acct)}


def _login(app: App, body: dict) -> dict:
    login = _str(body, "login").strip()
    password = _str(body, "password")
    if not login or not password:
        raise ApiError(400, "empty_credentials", "Введи логин и пароль.")
    acct = app.storage.verify_login(login, password)
    if not acct:
        raise ApiError(401, "invalid_credentials", "Неверный логин или пароль.")
    token = app.storage.create_session(acct["id"])
    return {"token": token, "account": account_public(app, acct)}


def _link_code(app: App, acct: dict) -> dict:
    res = app.storage.create_link_code(acct["id"])
    return {
        "code": res["code"],
        "expires_at": res["expires_at"],
        "ttl": res["ttl"],
        "bot_url": bot_url(),
        "deep_link": f"https://t.me/{cfg.BOT_USERNAME}?start=link_{res['code']}" if bot_configured() else None,
    }


def _wallet(app: App, acct: dict) -> dict:
    txs = app.storage.transactions(acct["id"], 50)
    return {
        "account": account_public(app, app.storage.get_account(acct["id"])),
        "transactions": [
            {
                "amount": t["amount"],
                "reason": t["reason"],
                "label": cfg.TX_LABELS.get(t["reason"], t["reason"]),
                "day": t["day"],
                "ts": t["ts"],
            }
            for t in txs
        ],
    }


def _lesson_detail(app: App, key: str, token: str | None) -> dict:
    lesson = app.lessons.get(key)
    if not lesson:
        raise ApiError(404, "not_found", "Урок не найден.")
    acct = _optional_account(app, token)
    has_course = bool(acct and app.storage.is_pro(acct["id"]))
    meta = lesson_meta(app, lesson)
    if not (lesson.free or has_course):
        return {
            "locked": True,
            "lesson": meta,
            "progress": None,
            "paywall": {
                "price_coins": cfg.COURSE_PRICE_COINS,
                "price_stars": cfg.PRO_PRICE_STARS,
                "pro_days": cfg.PRO_DAYS,
            },
            "account": account_public(app, acct) if acct else None,
        }
    data = lesson_content(app.content, lesson)
    return {
        "locked": False,
        "lesson": meta,
        "has_course": has_course,
        "logged_in": acct is not None,
        "content": {
            "type": data["type"],
            "short": data["short"],
            "when": data["when"],
            "formula": data["formula"],
            "table": data["table"],
            "signals": data["signals"],
            "examples": data["examples"],
            "tip": data["tip"],
            # правильные ответы не отправляем — проверка на сервере
            "quiz": [{"q": q["q"], "opts": q["opts"]} for q in data["quiz"]],
        },
        "progress": app.storage.progress_for(acct["id"], key) or None if acct else None,
        "account": account_public(app, acct) if acct else None,
    }


def _lesson_complete(app: App, key: str, body: dict, token: str | None) -> dict:
    lesson = app.lessons.get(key)
    if not lesson:
        raise ApiError(404, "not_found", "Урок не найден.")
    acct = _optional_account(app, token)
    has_course = bool(acct and app.storage.is_pro(acct["id"]))
    if not (lesson.free or has_course):
        raise ApiError(403, "locked", f"Урок откроется после покупки курса за {cfg.COURSE_PRICE_COINS} монет.")

    data = lesson_content(app.content, lesson)
    quiz = data["quiz"]
    answers_raw = body.get("answers", [])
    if answers_raw is None:
        answers_raw = []
    if not isinstance(answers_raw, list):
        raise ApiError(400, "invalid_answers", "Поле answers должно быть списком номеров вариантов.")

    results: list[dict] = []
    score: int | None = None
    total: int | None = None
    if quiz:
        total = len(quiz)
        score = 0
        for i, q in enumerate(quiz):
            given = answers_raw[i] if i < len(answers_raw) else None
            if isinstance(given, bool) or not isinstance(given, int) or not (0 <= given < len(q["opts"])):
                given = None
            ok = given == int(q["a"])
            if ok:
                score += 1
            results.append({
                "index": i,
                "given": given,
                "correct": int(q["a"]),
                "ok": ok,
                "answer_text": q["opts"][int(q["a"])],
                "why": q.get("why", ""),
            })

    progress = None
    fresh = None
    if acct:
        progress = app.storage.save_progress(acct["id"], key, score, total)
        fresh = app.storage.get_account(acct["id"])
    return {
        "lesson_key": key,
        "score": score,
        "total": total,
        "results": results,
        "saved": acct is not None,
        "progress": progress or None,
        "account": account_public(app, fresh) if fresh else None,
    }


def dispatch(app: App, method: str, path: str, body: dict | None = None,
             token: str | None = None) -> dict:
    """Маршрутизация API. path — без префикса /api (например, '/me')."""
    method = method.upper()
    body = body if isinstance(body, dict) else {}
    path = path.rstrip("/") or "/"

    if method == "GET":
        if path == "/health":
            return {"status": "ok", "time": int(time.time())}
        if path == "/config":
            return public_config(app)
        if path == "/course":
            return course_overview(app)
        if path == "/me":
            acct = _require_account(app, token)
            return {"account": account_public(app, acct)}
        if path == "/wallet":
            acct = _require_account(app, token)
            return _wallet(app, acct)
        if path.startswith("/lessons/"):
            key = path[len("/lessons/"):]
            if "/" in key:
                raise ApiError(404, "not_found", "Не найдено.")
            return _lesson_detail(app, key, token)

    if method == "POST":
        if path == "/auth/register":
            return _register(app, body)
        if path == "/auth/login":
            return _login(app, body)
        if path == "/auth/logout":
            _require_account(app, token)
            assert token is not None
            app.storage.delete_session(token)
            return {"logged_out": True}
        if path == "/bonus/claim":
            acct = _require_account(app, token)
            res = app.storage.claim_daily_bonus(acct["id"])
            fresh = app.storage.get_account(acct["id"])
            return {
                "claimed": res["claimed"],
                "amount": res["amount"],
                "streak": res["streak"],
                "balance": res["balance"],
                "account": account_public(app, fresh),
            }
        if path == "/link/code":
            acct = _require_account(app, token)
            return _link_code(app, acct)
        if path == "/course/buy":
            acct = _require_account(app, token)
            updated = app.storage.purchase_course_coins(acct["id"])
            return {
                "spent": cfg.COURSE_PRICE_COINS,
                "account": account_public(app, updated),
            }
        m = re.match(r"^/lessons/([^/]+)/complete$", path)
        if m:
            return _lesson_complete(app, m.group(1), body, token)

    if method not in ("GET", "POST"):
        raise ApiError(405, "method_not_allowed", "Метод не поддерживается.")
    raise ApiError(404, "not_found", "Такого API-метода нет.")


# ============================== HTTP-сервер ==============================
def _error_payload(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def make_handler(app: App, static_dir: Path | None):
    root = static_dir.resolve() if static_dir is not None else None

    class Handler(BaseHTTPRequestHandler):
        server_version = "EnglishTrainerAPI/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # noqa: A003
            pass  # не засоряем консоль каждым запросом

        # ---------------------------------------------------------- CORS
        def _allow_origin(self) -> str | None:
            if "*" in cfg.ALLOWED_ORIGINS:
                return "*"
            origin = self.headers.get("Origin")
            if origin and origin in cfg.ALLOWED_ORIGINS:
                return origin
            return None

        def _send_common(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            allow = self._allow_origin()
            if allow:
                self.send_header("Access-Control-Allow-Origin", allow)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Max-Age", "86400")

        def _send(self, status: int, body: bytes, content_type: str,
                  extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self._send_common()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, data, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

        # ---------------------------------------------------------- методы
        def do_OPTIONS(self):  # noqa: N802
            self.send_response(204)
            self._send_common()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_HEAD(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

        # ---------------------------------------------------------- роутинг
        def _handle(self, method: str) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            if path == "/api" or path.startswith("/api/"):
                self._handle_api(method, path, parsed.query)
                return
            if method == "GET" and root is not None:
                self._serve_static(path)
                return
            self._json(404, _error_payload("not_found", "Не найдено."))

        def _handle_api(self, method: str, path: str, query: str) -> None:
            token = None
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip() or None

            body: dict | None = None
            if method == "POST":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                if length > MAX_BODY_BYTES:
                    self._json(413, _error_payload("too_large", "Слишком большой запрос."))
                    return
                raw = self.rfile.read(length) if length > 0 else b""
                if raw:
                    try:
                        parsed_body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        self._json(400, _error_payload("bad_json", "Некорректный JSON в запросе."))
                        return
                    if not isinstance(parsed_body, dict):
                        self._json(400, _error_payload("bad_json", "Ожидался JSON-объект."))
                        return
                    body = parsed_body
                else:
                    body = {}

            api_path = path[4:] if len(path) > 4 else "/"  # "/api/me" -> "/me"
            try:
                data = dispatch(app, method, api_path, body, token)
                self._json(200, {"ok": True, "data": data})
            except ApiError as e:
                self._json(e.status, _error_payload(e.code, e.message))
            except StorageError as e:
                status = STORAGE_STATUS.get(e.code, 400)
                self._json(status, _error_payload(e.code, e.message))
            except Exception:
                log.exception("Ошибка API: %s %s", method, path)
                self._json(500, _error_payload("internal", "Внутренняя ошибка сервера. Попробуй позже."))

        # ---------------------------------------------------------- статика
        def _serve_static(self, path: str) -> None:
            assert root is not None
            rel = path.lstrip("/")
            if not rel:
                rel = "index.html"
            try:
                target = (root / rel).resolve()
                target.relative_to(root)
            except (ValueError, OSError):
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                self._send(404, "Страница не найдена".encode("utf-8"), "text/plain; charset=utf-8")
                return
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json",
                                                      "image/svg+xml"):
                if "charset" not in ctype:
                    ctype += "; charset=utf-8"
            cache = "no-cache"
            if target.suffix.lower() in (".css", ".js", ".svg", ".png", ".jpg", ".ico", ".txt", ".xml", ".webp"):
                cache = "public, max-age=300"
            try:
                data = target.read_bytes()
            except OSError:
                self._send(500, b"Read error", "text/plain; charset=utf-8")
                return
            self._send(200, data, ctype, {"Cache-Control": cache})

    return Handler


def make_server(host: str, port: int, app: App, static_dir: Path | None) -> ThreadingHTTPServer:
    handler = make_handler(app, static_dir)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


# ============================== запуск ==============================
def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="API и локальный сервер сайта English Trainer")
    ap.add_argument("--host", default="127.0.0.1", help="адрес (127.0.0.1 — только этот компьютер, 0.0.0.0 — вся сеть)")
    ap.add_argument("--port", type=int, default=cfg.API_PORT, help=f"порт (по умолчанию {cfg.API_PORT})")
    ap.add_argument("--db", default=str(cfg.DB_FILE), help="файл базы SQLite (по умолчанию data/bot.db)")
    ap.add_argument("--static", default=str(cfg.DOCS_DIR), help="папка со статическим сайтом (по умолчанию docs)")
    ap.add_argument("--no-static", action="store_true", help="не раздавать сайт, только API")
    args = ap.parse_args()

    app = App(args.db)
    static_dir: Path | None = None
    if not args.no_static:
        candidate = Path(args.static)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        if (candidate / "index.html").is_file():
            static_dir = candidate
        else:
            print(f"⚠  Сайт не найден в {candidate} — работает только API. "
                  f"Собери сайт: python make_site.py --out docs")
            print("   (или запусти с --no-static, чтобы убрать это предупреждение)")

    server = make_server(args.host, args.port, app, static_dir)
    host, port = args.host, args.port
    print("English Trainer API запущен")
    print(f"  API:  http://127.0.0.1:{port}/api/health")
    if static_dir is not None:
        print(f"  Сайт: http://127.0.0.1:{port}/  (папка {static_dir})")
    else:
        print("  Сайт: не раздаётся (только API)")
    if bot_configured():
        print(f"  Бот:  @{cfg.BOT_USERNAME} — {bot_url()}")
    else:
        print("  ⚠  BOT_USERNAME не задан (your_bot) — кнопки «Открыть бота» не будут работать, "
              "пока не пересоберёшь сайт с --bot <username>.")
    print(f"  Курс: {cfg.COURSE_PRICE_COINS} 🪙 навсегда или {cfg.PRO_PRICE_STARS} ⭐ / {cfg.PRO_DAYS} дн.")
    print("  Остановить: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен.")
    finally:
        server.server_close()
        app.close()


if __name__ == "__main__":
    main()
