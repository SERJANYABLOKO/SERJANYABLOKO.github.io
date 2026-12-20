# -*- coding: utf-8 -*-
"""Самопроверка API и HTTP-сервера (без интернета): python test_api.py

Поднимает настоящий сервер на 127.0.0.1 со случайным портом и проходит путь пользователя:
регистрация → вход → бонус → привязка Telegram → бесплатные уроки → покупка курса за монеты →
платные уроки → выход.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import config as cfg
from api import App, make_server
from course import lesson_content

TOKEN = {"value": ""}


def request(base: str, method: str, path: str, body: dict | None = None,
            token: str | None = None, headers: dict | None = None) -> tuple[int, dict | str, dict]:
    """Возвращает (статус, тело JSON или текст, заголовки)."""
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            status = resp.status
            resp_headers = dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
        resp_headers = dict(e.headers)
    ctype = resp_headers.get("Content-Type", "")
    if "application/json" in ctype:
        return status, json.loads(raw.decode("utf-8")), resp_headers
    return status, raw.decode("utf-8", "replace"), resp_headers


def api(base: str, method: str, path: str, body: dict | None = None, token: str | None = None,
        headers: dict | None = None) -> tuple[int, dict, dict]:
    status, payload, resp_headers = request(base, method, path, body, token, headers)
    if status != 204:
        assert isinstance(payload, dict), (status, payload)
    return status, payload, resp_headers


def ok(status: int, payload: dict, _headers=None, data=None):
    assert status == 200 and payload.get("ok") is True, (status, payload)
    if data is not None:
        assert payload["data"] == data, payload["data"]
    return payload["data"]


def err(status: int, payload: dict, code: int, error_code: str):
    assert status == code and payload.get("ok") is False, (status, payload)
    assert payload["error"]["code"] == error_code, payload


def main() -> None:
    old_bot = cfg.BOT_USERNAME
    cfg.BOT_USERNAME = "test_bot"
    try:
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            static = tmp / "www"
            static.mkdir()
            (static / "index.html").write_text("hello static", encoding="utf-8")
            (tmp / "secret.txt").write_text("TOP SECRET", encoding="utf-8")

            app = App(tmp / "test.db")
            server = make_server("127.0.0.1", 0, app, static)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                run_scenarios(base, app)
            finally:
                server.shutdown()
                server.server_close()
                app.close()
    finally:
        cfg.BOT_USERNAME = old_bot
    print("test_api.py: все сценарии прошли ✅")


def run_scenarios(base: str, app: App) -> None:
    # 1. health и публичная конфигурация
    data = ok(*api(base, "GET", "/api/health"))
    assert data["status"] == "ok"

    data = ok(*api(base, "GET", "/api/config"))
    eco = data["economy"]
    assert eco["course_price_coins"] == cfg.COURSE_PRICE_COINS == 500
    assert eco["pro_price_stars"] == cfg.PRO_PRICE_STARS == 199
    assert eco["max_daily_bonus"] == 40 and eco["daily_base"] == 15
    assert data["site"]["bot_username"] == "test_bot" and data["site"]["bot_configured"] is True
    assert data["site"]["bot_url"] == "https://t.me/test_bot"
    course = data["course"]
    assert course["lessons_total"] == 22 and course["free_lessons_count"] == 3
    assert len(course["modules"]) == 4
    free = set(course["free_lessons"])
    assert free == {"r_to-be", "r_articles", "t_present-simple"}
    assert sum(len(m["lessons"]) for m in course["modules"]) == 22

    # 2. GET /api/course — то же дерево курса
    course2 = ok(*api(base, "GET", "/api/course"))
    assert course2["lessons_total"] == 22

    # 3. Статика: index, 404, защита от выхода за пределы папки
    status, text, headers = request(base, "GET", "/")
    assert status == 200 and text == "hello static" and "text/html" in headers["Content-Type"], (status, text)
    status, text, _ = request(base, "GET", "/nope.html")
    assert status == 404
    status, text, _ = request(base, "GET", "/..%2fsecret.txt")
    assert status in (403, 404) and "TOP SECRET" not in str(text), (status, text)
    # HEAD работает без тела
    status, text, _ = request(base, "HEAD", "/index.html")
    assert status == 200

    # 4. Уроки без входа: бесплатный открыт, платный закрыт
    data = ok(*api(base, "GET", "/api/lessons/t_present-simple"))
    assert data["locked"] is False and data["logged_in"] is False and data["has_course"] is False
    assert data["lesson"]["title"] == "Present Simple"
    assert len(data["content"]["quiz"]) == 4
    for q in data["content"]["quiz"]:
        assert set(q.keys()) == {"q", "opts"}, q  # правильные ответы не утекают
    assert data["progress"] is None and data["account"] is None
    # правило — без теста
    data = ok(*api(base, "GET", "/api/lessons/r_to-be"))
    assert data["locked"] is False and data["content"]["quiz"] == [] and data["content"]["table"]

    data = ok(*api(base, "GET", "/api/lessons/t_past-simple"))
    assert data["locked"] is True and "content" not in data
    assert data["paywall"] == {"price_coins": 500, "price_stars": 199, "pro_days": 30}
    data = ok(*api(base, "GET", "/api/lessons/r_modals"))
    assert data["locked"] is True

    status, payload, _ = api(base, "GET", "/api/lessons/unknown-lesson")
    err(status, payload, 404, "not_found")

    # 5. Валидация регистрации
    status, payload, _ = api(base, "POST", "/api/auth/register",
                             {"username": "ab", "email": "a@b.ru", "password": "secret12"})
    err(status, payload, 400, "invalid_username")
    status, payload, _ = api(base, "POST", "/api/auth/register",
                             {"username": "leo", "email": "not-an-email", "password": "secret12"})
    err(status, payload, 400, "invalid_email")
    status, payload, _ = api(base, "POST", "/api/auth/register",
                             {"username": "leo", "email": "leo@example.com", "password": "short"})
    err(status, payload, 400, "weak_password")
    status, payload, _ = api(base, "POST", "/api/auth/register", {"username": 123, "email": [], "password": None})
    err(status, payload, 400, "invalid_username")

    # 6. Регистрация
    data = ok(*api(base, "POST", "/api/auth/register",
                   {"username": "leo", "email": "Leo@Example.com", "password": "secret12"}))
    token = data["token"]
    acc = data["account"]
    assert acc["username"] == "leo" and acc["email"] == "leo@example.com"
    assert acc["coins"] == 0 and acc["pro"] is False and acc["telegram_linked"] is False
    assert acc["bonus"]["available"] is True and acc["bonus"]["amount"] == 15 and acc["bonus"]["streak"] == 0
    assert acc["progress_summary"] == {"completed": 0, "total": 22}
    assert "pass_hash" not in acc and "salt" not in acc and "link_code" not in acc

    status, payload, _ = api(base, "POST", "/api/auth/register",
                             {"username": "other", "email": "LEO@example.com", "password": "secret12"})
    err(status, payload, 409, "email_taken")
    status, payload, _ = api(base, "POST", "/api/auth/register",
                             {"username": "LEO", "email": "other@example.com", "password": "secret12"})
    err(status, payload, 409, "username_taken")

    # 7. Защищённые методы без токена / с плохим токеном
    status, payload, _ = api(base, "GET", "/api/me")
    err(status, payload, 401, "unauthorized")
    status, payload, _ = api(base, "GET", "/api/me", token="garbage")
    err(status, payload, 401, "unauthorized")
    status, payload, _ = api(base, "GET", "/api/wallet")
    err(status, payload, 401, "unauthorized")
    status, payload, _ = api(base, "POST", "/api/bonus/claim")
    err(status, payload, 401, "unauthorized")

    # 8. Вход по email и по имени, неверный пароль
    status, payload, _ = api(base, "POST", "/api/auth/login", {"login": "leo@example.com", "password": "wrong-pass"})
    err(status, payload, 401, "invalid_credentials")
    status, payload, _ = api(base, "POST", "/api/auth/login", {"login": "", "password": ""})
    err(status, payload, 400, "empty_credentials")
    data = ok(*api(base, "POST", "/api/auth/login", {"login": "LEO@example.com", "password": "secret12"}))
    token2 = data["token"]
    assert token2 != token and data["account"]["id"] == acc["id"]
    data = ok(*api(base, "POST", "/api/auth/login", {"login": "leo", "password": "secret12"}))
    token3 = data["token"]
    # все три сессии работают независимо
    for t in (token, token2, token3):
        assert ok(*api(base, "GET", "/api/me", token=t))["account"]["id"] == acc["id"]

    # 9. Ежедневный бонус
    data = ok(*api(base, "POST", "/api/bonus/claim", token=token))
    assert data["claimed"] is True and data["amount"] == 15 and data["streak"] == 1 and data["balance"] == 15
    assert data["account"]["coins"] == 15 and data["account"]["bonus"]["available"] is False
    assert data["account"]["bonus"]["streak"] == 1
    data = ok(*api(base, "POST", "/api/bonus/claim", token=token))
    assert data["claimed"] is False and data["amount"] == 0 and data["balance"] == 15
    assert data["account"]["coins"] == 15

    # 10. Код привязки Telegram
    data = ok(*api(base, "POST", "/api/link/code", token=token))
    code = data["code"]
    assert len(code) == 6 and code.isalnum() and code == code.upper()
    assert data["deep_link"] == f"https://t.me/test_bot?start=link_{code}"
    assert data["bot_url"] == "https://t.me/test_bot"
    me = ok(*api(base, "GET", "/api/me", token=token))["account"]
    assert me["pending_link"]["code"] == code and me["pending_link"]["expires_at"] > time.time()

    # бот привязывает Telegram-аккаунт по этому коду
    tg_acct = app.storage.create_tg_account({"id": 777, "first_name": "Лев", "username": "leo_tg"})
    merged = app.storage.link_telegram_by_code(tg_acct["id"], code)
    assert merged["id"] == acc["id"]
    me = ok(*api(base, "GET", "/api/me", token=token))["account"]
    assert me["telegram_linked"] is True and me["tg_username"] == "leo_tg"
    assert me["coins"] == 15 + cfg.LINK_BONUS == 65 and me["pending_link"] is None
    status, payload, _ = api(base, "POST", "/api/link/code", token=token)
    err(status, payload, 409, "already_linked")

    # 11. Закрытый урок не проходится
    status, payload, _ = api(base, "POST", "/api/lessons/t_past-simple/complete",
                             {"answers": [0, 0, 0, 0]}, token=token)
    err(status, payload, 403, "locked")
    # бесплатный урок с токеном — можно, но ответы неверные
    data = ok(*api(base, "POST", "/api/lessons/t_present-simple/complete",
                   {"answers": [99, "x", None, -1]}, token=token))
    assert data["score"] == 0 and data["total"] == 4 and data["saved"] is True
    assert all(r["ok"] is False and r["given"] is None for r in data["results"])
    assert all(r["answer_text"] for r in data["results"])
    assert data["progress"]["best_score"] == 0 and data["progress"]["total"] == 4
    assert data["account"]["progress_summary"]["completed"] == 1
    # неверный тип answers
    status, payload, _ = api(base, "POST", "/api/lessons/t_present-simple/complete",
                             {"answers": "abc"}, token=token)
    err(status, payload, 400, "invalid_answers")

    # 12. Правило бесплатно: анонимно и с сохранением прогресса
    data = ok(*api(base, "POST", "/api/lessons/r_to-be/complete", {"answers": []}))
    assert data["score"] is None and data["total"] is None and data["saved"] is False and data["progress"] is None
    data = ok(*api(base, "POST", "/api/lessons/r_to-be/complete", {"answers": []}, token=token))
    assert data["saved"] is True and data["score"] is None and data["progress"]["best_score"] is None
    assert data["account"]["progress_summary"]["completed"] == 2
    data = ok(*api(base, "POST", "/api/lessons/r_articles/complete", {}, token=token))
    assert data["saved"] is True and data["account"]["progress_summary"]["completed"] == 3

    # 13. Правильные ответы на Present Simple: лучший результат сохраняется
    quiz = lesson_content(app.content, app.lessons["t_present-simple"])["quiz"]
    right = [q["a"] for q in quiz]
    data = ok(*api(base, "POST", "/api/lessons/t_present-simple/complete", {"answers": right}, token=token))
    assert data["score"] == 4 and data["total"] == 4 and all(r["ok"] for r in data["results"])
    assert all(r["why"] for r in data["results"] if r["why"])
    assert data["progress"]["best_score"] == 4
    # хуже — лучший результат не портится
    data = ok(*api(base, "POST", "/api/lessons/t_present-simple/complete",
                   {"answers": [right[0], (right[1] + 1) % 4, right[2], (right[3] + 1) % 4]}, token=token))
    assert data["score"] == 2 and data["progress"]["best_score"] == 4

    # 14. Кошелёк: история операций
    data = ok(*api(base, "GET", "/api/wallet", token=token))
    assert data["account"]["coins"] == 65
    reasons = [t["reason"] for t in data["transactions"]]
    assert reasons.count("daily_bonus") == 1 and reasons.count("link_bonus") == 1, reasons
    bonus_tx = next(t for t in data["transactions"] if t["reason"] == "daily_bonus")
    assert bonus_tx["amount"] == 15 and bonus_tx["label"] == "Ежедневный бонус"
    link_tx = next(t for t in data["transactions"] if t["reason"] == "link_bonus")
    assert link_tx["amount"] == 50 and "Telegram" in link_tx["label"]

    # 15. Покупка курса за монеты: не хватает
    status, payload, _ = api(base, "POST", "/api/course/buy", token=token)
    err(status, payload, 400, "not_enough_coins")
    assert "435" in payload["error"]["message"]  # 500 - 65
    assert ok(*api(base, "GET", "/api/me", token=token))["account"]["pro"] is False

    # докидываем монеты (как будто пользователь позанимался в боте)
    app.storage.credit_coins(acc["id"], 435, "test")
    data = ok(*api(base, "POST", "/api/course/buy", token=token))
    assert data["spent"] == 500
    acc2 = data["account"]
    assert acc2["pro"] is True and acc2["coins"] == 0
    assert acc2["pro_until_ts"] > int(time.time()) + 3600 * 24 * 365 * 9
    # повторно купить нельзя
    status, payload, _ = api(base, "POST", "/api/course/buy", token=token)
    err(status, payload, 409, "already_unlocked")
    # в истории — списание
    wallet = ok(*api(base, "GET", "/api/wallet", token=token))
    purchase = next(t for t in wallet["transactions"] if t["reason"] == "course_purchase")
    assert purchase["amount"] == -500 and "курс" in purchase["label"].lower()

    # 16. После покупки платный урок открывается и проходится
    data = ok(*api(base, "GET", "/api/lessons/t_past-simple", token=token))
    assert data["locked"] is False and data["has_course"] is True
    assert data["lesson"]["title"] == "Past Simple" and len(data["content"]["quiz"]) == 4
    quiz = lesson_content(app.content, app.lessons["t_past-simple"])["quiz"]
    data = ok(*api(base, "POST", "/api/lessons/t_past-simple/complete",
                   {"answers": [q["a"] for q in quiz]}, token=token))
    assert data["score"] == 4 and data["total"] == 4 and data["saved"] is True
    assert data["account"]["progress_summary"]["completed"] == 4
    # платный урок без входа остаётся закрытым
    data = ok(*api(base, "GET", "/api/lessons/t_past-simple"))
    assert data["locked"] is True
    status, payload, _ = api(base, "POST", "/api/lessons/t_past-simple/complete", {"answers": [0, 0, 0, 0]})
    err(status, payload, 403, "locked")

    # 17. Выход: сессия удаляется, остальные сессии живы
    ok(*api(base, "POST", "/api/auth/logout", token=token))
    status, payload, _ = api(base, "GET", "/api/me", token=token)
    err(status, payload, 401, "unauthorized")
    assert ok(*api(base, "GET", "/api/me", token=token2))["account"]["id"] == acc["id"]

    # 18. CORS
    status, _, headers = api(base, "OPTIONS", "/api/me", headers={"Origin": "https://example.github.io"})
    assert status == 204
    assert headers.get("Access-Control-Allow-Origin") in ("*", "https://example.github.io")
    assert "Authorization" in headers.get("Access-Control-Allow-Headers", "")
    status, payload, headers = api(base, "GET", "/api/health", headers={"Origin": "https://example.github.io"})
    assert status == 200 and headers.get("Access-Control-Allow-Origin") in ("*", "https://example.github.io")

    # 19. Ошибки протокола
    req = urllib.request.Request(base + "/api/auth/login", data=b"{not json",
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=10)
        raise AssertionError("ожидалась ошибка 400")
    except urllib.error.HTTPError as e:
        assert e.code == 400
        body = json.loads(e.read().decode("utf-8"))
        assert body["error"]["code"] == "bad_json"
    status, payload, _ = api(base, "POST", "/api/auth/login", [1, 2, 3])  # type: ignore[arg-type]
    err(status, payload, 400, "bad_json")
    status, payload, _ = api(base, "GET", "/api/nope")
    err(status, payload, 404, "not_found")
    status, payload, _ = api(base, "POST", "/api/me")
    err(status, payload, 404, "not_found")

    # 20. Аккаунты, созданные в боте, видны в общей статистике
    stats = app.storage.admin_stats()
    assert stats["accounts"] == 1 and stats["linked"] == 1 and stats["pro"] == 1, stats
    assert stats["coins_in_circulation"] == 0
    assert stats["referrals_total"] == 0 and stats["referrals_rewarded"] == 0, stats


if __name__ == "__main__":
    main()
