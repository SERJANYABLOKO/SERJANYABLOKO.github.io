# -*- coding: utf-8 -*-
"""Telegram-бот «English Trainer»: тренажёр английского, монеты и курс Pro.

Запуск:   python bot.py          (токен из переменной BOT_TOKEN или файла token.txt)
Проверка: python bot.py --check  (без токена: покажет темы и примеры вопросов)
Зависимостей нет — только стандартная библиотека Python 3.10+.

Монеты:
  • ежедневный бонус (растёт с серией дней),
  • +1 монета за верный ответ (до 50 в день),
  • +50 монет за привязку Telegram к аккаунту сайта.
Курс Pro открывается за Stars (30 дней) или за монеты (навсегда).
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import config as cfg
from config import (  # noqa: F401  (часть имён реэкспортируется для selftest.py)
    ADMIN_ID, COIN_PER_CORRECT, COURSE_PRICE_COINS, DAILY_BASE, DAILY_COIN_CAP, DAILY_STEP,
    DAILY_STREAK_CAP, FREE_DAILY, INVOICE_PAYLOAD, LINK_BONUS, MAX_DAILY_BONUS, PRO_DAYS,
    PRO_PRICE_STARS, REF_DAYS_FRIEND, REF_DAYS_REFERRER, daily_bonus_for, today_local,
)
from content import Content, Question
from storage import Storage, StorageError

BASE_DIR = cfg.BASE_DIR
TOKEN_FILE = cfg.TOKEN_FILE
DB_FILE = cfg.DB_FILE
MSK = cfg.MSK

CODE_RE = re.compile(r"^[A-Za-z0-9]{6}$")
LINK_ARG_RE = re.compile(r"^link_([A-Za-z0-9]{6})$", re.IGNORECASE)
REF_ARG_RE = re.compile(r"^ref_([A-Za-z0-9]{4,16})$", re.IGNORECASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("english-bot")


# ============================== Telegram API ==============================
class Api:
    """Минимальный клиент Telegram Bot API поверх стандартной библиотеки."""

    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method: str, **params) -> dict:
        params = {k: v for k, v in params.items() if v is not None}
        data = json.dumps(params, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + method, data=data, headers={"Content-Type": "application/json; charset=utf-8"}
        )
        http_timeout = 45 if method == "getUpdates" else 30
        try:
            with urllib.request.urlopen(req, timeout=http_timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {"ok": False, "description": f"HTTP {e.code}: {raw[:200]}"}
        except Exception as e:  # сеть, таймаут и т.п.
            return {"ok": False, "description": f"{type(e).__name__}: {e}"}
        if not payload.get("ok") and method not in ("getUpdates",):
            log.warning("Telegram API %s: %s", method, payload.get("description"))
        return payload


def ikb(rows: list[list[tuple[str, str]]]) -> dict:
    """Inline-клавиатура из рядов (текст кнопки, callback_data или https-ссылка)."""
    keyboard = []
    for row in rows:
        buttons = []
        for text, data in row:
            if isinstance(data, str) and data.startswith(("http://", "https://")):
                buttons.append({"text": text, "url": data})
            else:
                buttons.append({"text": text, "callback_data": data})
        keyboard.append(buttons)
    return {"inline_keyboard": keyboard}


def fmt_date(ts: float) -> str:
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m.%Y")


def coins_word(n: int) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "монета"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "монеты"
    return "монет"


def days_word(n: int) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "дня"
    return "дней"


# ============================== сессии ==============================
@dataclass
class Session:
    sid: str
    account_id: int
    topic_id: str
    questions: list[Question]
    idx: int = 0
    correct: int = 0
    answered: bool = False
    capped: bool = False          # раунд урезан дневным лимитом
    results: list[bool] = field(default_factory=list)
    coins_earned: int = 0
    created_at: float = field(default_factory=time.time)


SESSIONS: dict[str, Session] = {}


# ============================== бот ==============================
class Bot:
    def __init__(self, api: Api, content: Content, storage: Storage, admin_id: int | None = None,
                 bot_username: str | None = None):
        self.api = api
        self.content = content
        self.storage = storage
        self.admin_id = admin_id
        self.bot_username = (bot_username or cfg.BOT_USERNAME or "chaneltelebot").strip().lstrip("@")
        self.rng = random.Random()

    # ------------------------------------------------------------ роутинг
    def handle_update(self, upd: dict) -> None:
        if "pre_checkout_query" in upd:
            self._on_pre_checkout(upd["pre_checkout_query"])
        elif "callback_query" in upd:
            self._on_callback(upd["callback_query"])
        elif "message" in upd:
            self._on_message(upd["message"])

    # ---------------------------------------------------------- сообщения
    def _on_message(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        user = msg.get("from")
        if not user or chat.get("type") != "private":
            return
        existing = self.storage.get_account_by_tg(user["id"])
        is_new = existing is None
        acct = existing if existing is not None else self.storage.create_tg_account(user)
        chat_id = chat["id"]

        if "successful_payment" in msg:
            self._on_successful_payment(chat_id, user, acct, msg["successful_payment"])
            return

        text = (msg.get("text") or "").strip()
        if not text:
            return
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower() if parts else ""
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/start":
            if arg:
                m = REF_ARG_RE.match(arg)
                if m:
                    self._on_ref_start(acct, user, chat_id, m.group(1), is_new)
                    return
                m = LINK_ARG_RE.match(arg)
                if m:
                    self._try_link_code(acct, chat_id, m.group(1))
                    return
                low = arg.lower()
                if low == "ref":
                    self._show_referral(chat_id, user, acct)
                    return
                if low == "pro":
                    self._show_pro(chat_id, acct)
                    return
                if low == "wallet":
                    self._show_wallet(chat_id, acct)
                    return
                if arg in self.content.topics:
                    self._start_topic(acct, chat_id, arg)
                    return
            self._show_main(chat_id, user, acct)
        elif cmd == "/menu":
            self._show_main(chat_id, user, acct)
        elif cmd in ("/ref", "/invite"):
            self._show_referral(chat_id, user, acct)
        elif cmd == "/pro":
            self._show_pro(chat_id, acct)
        elif cmd == "/wallet":
            self._show_wallet(chat_id, acct)
        elif cmd == "/bonus":
            res = self.storage.claim_daily_bonus(acct["id"])
            if res["claimed"]:
                self._show(chat_id, f"🎁 Ежедневный бонус: +{res['amount']} {coins_word(res['amount'])}!\n\n"
                                    f"🔥 Серия: {res['streak']} дн. · 💰 Баланс: {res['balance']} 🪙\n\n"
                                    "Возвращайся завтра — награда вырастет.",
                           ikb([[("💰 Кошелёк", "m:wallet"), ("🎯 Тренировка", "m:tr")]]))
            else:
                self._show(chat_id, f"Бонус за сегодня уже получен ✅\n\n"
                                    f"🔥 Серия: {res['streak']} дн. · 💰 Баланс: {res['balance']} 🪙\n\n"
                                    "Завтра бонус снова будет доступен.",
                           ikb([[("💰 Кошелёк", "m:wallet"), ("🎯 Тренировка", "m:tr")]]))
        elif cmd == "/link":
            if arg:
                self._try_link_code(acct, chat_id, arg.split()[0])
            else:
                self._show_link_help(chat_id, acct)
        elif cmd == "/help":
            self._show_help(chat_id, acct)
        elif cmd == "/stats" and self.admin_id and user["id"] == self.admin_id:
            self._show_admin_stats(chat_id)
        elif CODE_RE.match(text):
            # Пользователь просто отправил код с сайта
            self._try_link_code(acct, chat_id, text)
        else:
            self._show_main(chat_id, user, acct)

    # ---------------------------------------------------------- callbacks
    def _on_callback(self, cb: dict) -> None:
        user = cb.get("from")
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")
        data = cb.get("data") or ""
        alert: str | None = None
        try:
            if not user or not chat_id:
                return
            acct = self.storage.create_tg_account(user)
            aid = acct["id"]

            if data == "m:menu":
                self._show_main(chat_id, user, acct, edit_message_id=message_id)
            elif data == "m:tr":
                self._show_training(chat_id, acct, edit_message_id=message_id)
            elif data == "m:prof":
                self._show_profile(chat_id, user, acct, edit_message_id=message_id)
            elif data == "m:pro":
                self._show_pro(chat_id, acct, edit_message_id=message_id)
            elif data == "m:ref":
                self._show_referral(chat_id, user, acct, edit_message_id=message_id)
            elif data == "m:wallet":
                self._show_wallet(chat_id, acct, edit_message_id=message_id)
            elif data == "m:bonus":
                res = self.storage.claim_daily_bonus(aid)
                if res["claimed"]:
                    alert = f"🎁 +{res['amount']} {coins_word(res['amount'])}! Серия: {res['streak']} дн."
                else:
                    alert = f"Бонус за сегодня уже получен. Серия: {res['streak']} дн. Возвращайся завтра!"
                self._show_wallet(chat_id, self._fresh(aid), edit_message_id=message_id)
            elif data == "m:link":
                self._show_link_help(chat_id, acct, edit_message_id=message_id)
            elif data == "m:buy":
                self._send_invoice(chat_id)
            elif data == "m:buy_coins":
                self._confirm_buy_coins(chat_id, acct, message_id, alert_box := [None])
                alert = alert_box[0]
            elif data == "m:buy_coins_yes":
                alert = self._buy_course_with_coins(chat_id, acct, message_id)
            elif data == "m:help":
                self._show_help(chat_id, acct, edit_message_id=message_id)
            elif data == "m:list_w":
                self._show_words_list(chat_id, acct, edit_message_id=message_id)
            elif data == "m:list_t":
                self._show_tenses_list(chat_id, acct, edit_message_id=message_id)
            elif data.startswith("s:"):
                self._start_topic(acct, chat_id, data[2:], edit_message_id=message_id)
            elif data.startswith("a:"):
                parts = data.split(":")
                if len(parts) == 3 and parts[2].lstrip("-").isdigit():
                    self._on_answer(acct, chat_id, message_id, parts[1], int(parts[2]))
            elif data.startswith("n:"):
                self._on_next(acct, chat_id, message_id, data[2:])
        finally:
            self.api.call("answerCallbackQuery", callback_query_id=cb["id"], text=alert)

    # ------------------------------------------------------------ утилиты
    def _fresh(self, account_id: int) -> dict:
        return self.storage.get_account(account_id)  # type: ignore[return-value]

    def _show(self, chat_id: int, text: str, kb: dict | None = None, edit_message_id: int | None = None) -> None:
        if edit_message_id:
            r = self.api.call(
                "editMessageText", chat_id=chat_id, message_id=edit_message_id, text=text, reply_markup=kb
            )
            if not r.get("ok") and "message is not modified" not in str(r.get("description", "")):
                # сообщение могло быть удалено/старше 48ч — отправляем новое
                self.api.call("sendMessage", chat_id=chat_id, text=text, reply_markup=kb)
        else:
            self.api.call("sendMessage", chat_id=chat_id, text=text, reply_markup=kb)

    def _free_left(self, account_id: int) -> int:
        used = self.storage.answers_today(account_id, today_local().isoformat())
        return max(0, FREE_DAILY - used)

    def _status_line(self, acct: dict) -> str:
        if self.storage.is_pro(acct["id"]):
            return f"💎 Курс Pro открыт до {fmt_date(self.storage.pro_until(acct['id']))}"
        used = FREE_DAILY - self._free_left(acct["id"])
        return f"🎁 Бесплатный план: сегодня отвечено {min(used, FREE_DAILY)} из {FREE_DAILY}"

    def _bonus_info(self, acct: dict) -> dict:
        return cfg.bonus_info(acct)

    # ------------------------------------------------------------ экраны
    def _show_main(self, chat_id: int, user: dict, acct: dict, edit_message_id: int | None = None) -> None:
        acct = self._fresh(acct["id"])
        name = user.get("first_name") or acct.get("username") or "друг"
        bi = self._bonus_info(acct)
        lines = [
            f"👋 Привет, {name}!",
            "",
            "Я — тренажёр английского на коротких вопросах: слова, неправильные глаголы и 12 времён. "
            "После каждого ответа — объяснение.",
            "",
            self._status_line(acct),
            f"💰 Монеты: {acct['coins']} 🪙",
            f"🤝 За друзей: +{REF_DAYS_REFERRER} дней Pro тебе и +{REF_DAYS_FRIEND} дня другу",
        ]
        if bi["available"]:
            lines.append(f"🎁 Доступен ежедневный бонус: +{bi['amount']} 🪙")
        lines += ["", "Выбери действие:"]
        rows: list[list[tuple[str, str]]] = [[("🎯 Тренировка", "m:tr"), ("💰 Кошелёк", "m:wallet")]]
        if bi["available"]:
            rows.append([(f"🎁 Забрать бонус +{bi['amount']} 🪙", "m:bonus")])
        rows += [
            [("🤝 Пригласить друзей", "m:ref"), ("💎 Курс Pro", "m:pro")],
            [("📊 Профиль", "m:prof"), ("❓ Помощь", "m:help")],
        ]
        self._show(chat_id, "\n".join(lines), ikb(rows), edit_message_id)

    def _show_training(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        if self.storage.is_pro(aid):
            text = "🎯 Тренировка\n\nВыбери раздел:"
            kb = ikb([
                [("📚 Слова · 20 тем", "m:list_w"), ("⏳ Времена · 12", "m:list_t")],
                [("🔤 Неправильные глаголы", "s:irr")],
                [("🎲 Микс времён · 10 вопросов", "s:mix_tenses")],
                [("⬅️ В меню", "m:menu")],
            ])
        else:
            rows: list[list[tuple[str, str]]] = [
                [(f"{t.icon} {t.button}", f"s:{t.id}")] for t in self.content.free_topics()
            ]
            rows += [
                [("💎 Открыть все темы (Pro)", "m:pro")],
                [("⬅️ В меню", "m:menu")],
            ]
            text = (
                "🎯 Тренировка\n\n"
                f"Бесплатно сегодня осталось вопросов: {self._free_left(aid)} из {FREE_DAILY}.\n"
                f"✅ За верный ответ — +{COIN_PER_CORRECT} 🪙 (до {DAILY_COIN_CAP} 🪙 в день).\n\n"
                "Доступные темы:"
            )
            kb = ikb(rows)
        self._show(chat_id, text, kb, edit_message_id)

    def _show_words_list(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        if not self.storage.is_pro(acct["id"]):
            self._show_pro(chat_id, acct, edit_message_id, locked_title="Слова по темам")
            return
        topics = self.content.word_topics()
        rows: list[list[tuple[str, str]]] = []
        for i in range(0, len(topics), 2):
            rows.append([(t.button, f"s:{t.id}") for t in topics[i:i + 2]])
        rows.append([("⬅️ К тренировке", "m:tr")])
        self._show(chat_id, "📚 Слова · 20 тем\n\nВыбери тему — в каждой 50 слов:", ikb(rows), edit_message_id)

    def _show_tenses_list(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        if not self.storage.is_pro(acct["id"]):
            self._show_pro(chat_id, acct, edit_message_id, locked_title="Все времена")
            return
        topics = self.content.tense_topics()
        rows: list[list[tuple[str, str]]] = []
        for i in range(0, len(topics), 2):
            rows.append([(t.button, f"s:{t.id}") for t in topics[i:i + 2]])
        rows.append([("🎲 Микс времён · 10 вопросов", "s:mix_tenses")])
        rows.append([("⬅️ К тренировке", "m:tr")])
        self._show(chat_id, "⏳ Времена · 12\n\nВыбери время — 4 вопроса с объяснениями:", ikb(rows), edit_message_id)

    def _link_status(self, acct: dict) -> str:
        if acct.get("email"):
            return f"🔗 Аккаунт сайта: {acct['username']} · Telegram привязан"
        return "🔗 Сайт: не привязан (нажми «Кошелёк» → «Привязать сайт», чтобы получить +50 🪙)"

    def _show_profile(self, chat_id: int, user: dict, acct: dict, edit_message_id: int | None = None) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        stats = self.storage.stats(aid, today_local())
        name = user.get("first_name") or acct.get("username") or "друг"
        if self.storage.is_pro(aid):
            plan = f"💎 Курс Pro открыт до {fmt_date(self.storage.pro_until(aid))}"
        else:
            used = FREE_DAILY - self._free_left(aid)
            plan = f"🎁 Бесплатный план · сегодня {min(used, FREE_DAILY)}/{FREE_DAILY} вопросов"
        ref = self.storage.referral_stats(aid)
        text = (
            "📊 Профиль\n\n"
            f"👤 {name}\n"
            f"{plan}\n"
            f"💰 Монеты: {acct['coins']} 🪙\n"
            f"🔥 Серия дней: {stats.streak} · рекорд: {stats.best_streak}\n"
            f"📝 Ответов всего: {stats.total} · точность {stats.accuracy}%\n"
            f"🤝 Друзей приглашено: {ref['total']} · заработано +{ref['days_earned']} {days_word(ref['days_earned'])} Pro\n"
            f"{self._link_status(acct)}"
        )
        kb = ikb([
            [("🎯 Тренировка", "m:tr"), ("🤝 Пригласить друзей", "m:ref")],
            [("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")],
        ])
        self._show(chat_id, text, kb, edit_message_id)

    def _show_help(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        text = (
            "❓ Помощь\n\n"
            "1. Нажми «🎯 Тренировка» и выбери тему.\n"
            "2. Отвечай на вопросы, нажимая на вариант.\n"
            "3. После каждого ответа — объяснение, почему так.\n\n"
            "🪙 Монеты дают бесплатно:\n"
            f"• 🎁 ежедневный бонус — от {DAILY_BASE} до {MAX_DAILY_BONUS} 🪙 (растёт с серией дней);\n"
            f"• ✅ +{COIN_PER_CORRECT} 🪙 за каждый верный ответ (до {DAILY_COIN_CAP} 🪙 в день);\n"
            f"• 🔗 +{LINK_BONUS} 🪙 за привязку Telegram к аккаунту сайта.\n\n"
            f"💎 Курс Pro: все 20 тем слов, 12 времён и микс без дневного лимита, плюс все уроки на сайте. "
            f"Открыть можно за {PRO_PRICE_STARS} ⭐ на {PRO_DAYS} дней или за {COURSE_PRICE_COINS} 🪙 навсегда.\n\n"
            f"🎁 Бесплатно в боте: неправильные глаголы, тема «Люди и семья» и Present Simple — {FREE_DAILY} вопросов в день.\n\n"
            "🤝 Реферальная программа:\n"
            f"• друг открывает бота по твоей ссылке и сразу получает +{REF_DAYS_FRIEND} дня Pro;\n"
            f"• ты получаешь +{REF_DAYS_REFERRER} дней Pro, когда друг завершит первый раунд.\n"
            "Личная ссылка и статистика — в разделе «🤝 Пригласить друзей» или по команде /ref.\n\n"
            "Команды: /start — меню, /wallet — кошелёк, /bonus — бонус дня, /ref — пригласить друзей, "
            "/link КОД — привязать сайт, /pro — курс."
        )
        kb = ikb([
            [("🎯 Тренировка", "m:tr"), ("🤝 Пригласить друзей", "m:ref")],
            [("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")],
        ])
        self._show(chat_id, text, kb, edit_message_id)

    def _show_pro(self, chat_id: int, acct: dict, edit_message_id: int | None = None,
                  locked_title: str | None = None) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        pro = self.storage.is_pro(aid)
        coins = int(acct["coins"])
        lines = ["💎 Курс English Trainer Pro", ""]
        if locked_title:
            lines += [f"«{locked_title}» доступно в курсе Pro.", ""]
        lines += [
            "Что открывается:",
            "• все 20 тем слов — 1000 слов с переводом",
            "• все 12 времён и микс времён",
            f"• без дневного лимита в боте (сейчас {FREE_DAILY} вопросов в день)",
            "• все 22 урока курса на сайте и сохранение прогресса",
            "",
            "Как открыть:",
            f"⭐ Telegram Stars: {PRO_PRICE_STARS} ⭐ за {PRO_DAYS} дней — оплата прямо в чате, активируется сразу.",
            f"🪙 Монеты: {COURSE_PRICE_COINS} 🪙 — курс навсегда. Монеты дают бесплатно: ежедневный бонус, "
            f"+{COIN_PER_CORRECT} 🪙 за верный ответ (до {DAILY_COIN_CAP} в день) и +{LINK_BONUS} 🪙 за привязку сайта.",
            "",
            f"💰 У тебя {coins} 🪙.",
        ]
        if pro:
            lines += ["", f"✅ Курс уже открыт до {fmt_date(self.storage.pro_until(aid))} — "
                          f"оплата Stars продлит его ещё на {PRO_DAYS} дней."]
            label = f"⭐ Продлить за {PRO_PRICE_STARS} ⭐"
            rows = [[(label, "m:buy")], [("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")]]
        else:
            rows = [
                [(f"⭐ Оплатить {PRO_PRICE_STARS} ⭐", "m:buy")],
                [(f"🪙 Купить навсегда за {COURSE_PRICE_COINS} 🪙", "m:buy_coins")],
                [("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")],
            ]
        self._show(chat_id, "\n".join(lines), ikb(rows), edit_message_id)

    def _show_limit(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        text = (
            "🎁 Бесплатные вопросы на сегодня закончились\n\n"
            f"Ты ответил на {FREE_DAILY} вопросов — лимит бесплатного плана на сегодня исчерпан.\n"
            "Завтра лимит обновится. А можно открыть 💎 курс Pro: все 20 тем слов, все 12 времён и микс "
            f"без лимита — за {PRO_PRICE_STARS} ⭐ или за {COURSE_PRICE_COINS} 🪙 навсегда "
            "(монеты дают бесплатно за бонусы и верные ответы)."
        )
        kb = ikb([
            [("💎 Открыть курс Pro", "m:pro")],
            [("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")],
        ])
        self._show(chat_id, text, kb, edit_message_id)

    # ------------------------------------------------------------ рефералы
    def _ref_link(self, account_id: int) -> str:
        code = self.storage.get_ref_code(account_id)
        return f"https://t.me/{self.bot_username}?start=ref_{code}"

    def _ref_share_url(self, link: str) -> str:
        text = (
            "Присоединяйся к тренажёру английского Serjant Lab! "
            f"По моей ссылке тебе сразу +{REF_DAYS_FRIEND} {days_word(REF_DAYS_FRIEND)} Pro 🎁"
        )
        return (
            "https://t.me/share/url?url=" + urllib.parse.quote(link, safe="")
            + "&text=" + urllib.parse.quote(text, safe="")
        )

    def _on_ref_start(self, acct: dict, user: dict, chat_id: int, code: str, is_new: bool) -> None:
        """Обработка /start ref_КОД: привязка нового друга и +3 дня Pro ему."""
        if not is_new:
            referrer = self.storage.get_account_by_ref_code(code)
            if referrer and int(referrer["id"]) == int(acct["id"]):
                notice = "Это твоя собственная ссылка 🙂 Отправь её другу — и вы оба получите дни Pro!"
            elif referrer is not None:
                notice = (
                    "Ссылка друга действует только для новых пользователей — ты уже с нами 🙌\n"
                    f"Приглашай своих друзей: тебе +{REF_DAYS_REFERRER} дней Pro, другу +{REF_DAYS_FRIEND} дня Pro."
                )
            else:
                notice = "Ссылка не сработала: возможно, она устарела. Но ты можешь приглашать сам(а)!"
            self._show_referral(chat_id, user, acct, notice=notice)
            return

        res = self.storage.attach_referral(acct["id"], code, REF_DAYS_FRIEND)
        if res["status"] != "attached":
            self._show_main(chat_id, user, acct)
            return
        referrer = res["referrer"]
        ref_name = referrer.get("username") or referrer.get("tg_username") or "друг"
        name = user.get("first_name") or acct.get("username") or "друг"
        days = res["friend_days"]
        text = (
            f"🎉 Добро пожаловать в Serjant Lab, {name}!\n\n"
            f"Тебя пригласил(а) {ref_name} — и тебе сразу начислено 🎁 +{days} {days_word(days)} Pro!\n"
            f"💎 Pro активен до {fmt_date(res['pro_until'])}: все 20 тем слов, 12 времён и микс без дневного лимита.\n\n"
            f"Когда ты завершишь свой первый раунд, {ref_name} тоже получит +{REF_DAYS_REFERRER} дней Pro. "
            "Так что смело начинай! 🎯"
        )
        kb = ikb([
            [("🎯 Начать тренировку", "m:tr")],
            [("💰 Кошелёк", "m:wallet"), ("🤝 Пригласить друзей", "m:ref")],
        ])
        self._show(chat_id, text, kb)

    def _show_referral(self, chat_id: int, user: dict, acct: dict,
                       edit_message_id: int | None = None, notice: str | None = None) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        link = self._ref_link(aid)
        st = self.storage.referral_stats(aid)
        lines: list[str] = []
        if notice:
            lines += [notice, ""]
        lines += [
            "🤝 Пригласи друзей — получай Pro бесплатно",
            "",
            f"🎁 Другу: +{REF_DAYS_FRIEND} {days_word(REF_DAYS_FRIEND)} Pro сразу после перехода по твоей ссылке.",
            f"💎 Тебе: +{REF_DAYS_REFERRER} {days_word(REF_DAYS_REFERRER)} Pro, когда друг завершит первый раунд.",
            "",
            "Твоя личная ссылка:",
            link,
            "",
            "📊 Статистика:",
            f"• Пришло друзей: {st['total']}",
            f"• Завершили первый раунд: {st['rewarded']}",
            f"• Ждут первого раунда: {st['pending']}",
            f"• Ты заработал(а): +{st['days_earned']} {days_word(st['days_earned'])} Pro",
            f"• Друзьям подарено: {st['days_gifted']} {days_word(st['days_gifted'])} Pro",
        ]
        if st["recent"]:
            lines += ["", "Последние приглашённые:"]
            for item in st["recent"]:
                if item["status"] == "rewarded":
                    tail = f"+{item['days']} {days_word(item['days'])} Pro"
                    lines.append(f"✅ {item['name']} — {tail}")
                else:
                    lines.append(f"⏳ {item['name']} — ждёт первый раунд")
        rows: list[list[tuple[str, str]]] = [
            [("📤 Поделиться ссылкой", self._ref_share_url(link))],
            [("🎯 Тренировка", "m:tr"), ("⬅️ В меню", "m:menu")],
        ]
        self._show(chat_id, "\n".join(lines), ikb(rows), edit_message_id)

    def _notify_referrer_reward(self, reward: dict) -> None:
        ref_acct = reward.get("referrer") or {}
        tg_id = ref_acct.get("tg_id")
        if not tg_id:
            return
        days = reward["days"]
        text = (
            "🎉 Твой друг завершил первый раунд!\n\n"
            f"Тебе начислено +{days} {days_word(days)} Pro.\n"
            f"💎 Pro активен до {fmt_date(reward['pro_until'])}.\n\n"
            f"Приглашай ещё: за каждого друга +{REF_DAYS_REFERRER} дней Pro, а другу +{REF_DAYS_FRIEND} дня Pro."
        )
        kb = ikb([[("🤝 Пригласить друзей", "m:ref"), ("🎯 Тренировка", "m:tr")]])
        try:
            self.api.call("sendMessage", chat_id=int(tg_id), text=text, reply_markup=kb)
        except Exception:
            log.exception("Не удалось уведомить пригласившего (tg_id=%s)", tg_id)

    # ------------------------------------------------------------ кошелёк и монеты
    def _show_wallet(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        bi = self._bonus_info(acct)
        coins = int(acct["coins"])
        pro = self.storage.is_pro(aid)
        lines = ["💰 Кошелёк", "", f"🪙 Монеты: {coins}"]
        if pro:
            lines.append(f"💎 Курс Pro открыт до {fmt_date(self.storage.pro_until(aid))} (без лимита)")
        else:
            lines.append(f"💎 Курс Pro: не открыт · цена {COURSE_PRICE_COINS} 🪙 навсегда или {PRO_PRICE_STARS} ⭐ на {PRO_DAYS} дней")
        lines.append(self._link_status(acct))
        lines += [
            "",
            "Как заработать монеты:",
            f"🎁 Ежедневный бонус: от {DAILY_BASE} до {MAX_DAILY_BONUS} 🪙 — серия растёт каждый день "
            f"(сейчас серия: {bi['streak']} дн.)",
        ]
        if bi["available"]:
            lines.append(f"   Доступно сегодня: +{bi['amount']} 🪙")
        else:
            lines.append(f"   Сегодняшний бонус уже получен ✅ (серия: {bi['streak']} дн.)")
        lines += [
            f"✅ +{COIN_PER_CORRECT} 🪙 за каждый верный ответ в тренировке (до {DAILY_COIN_CAP} 🪙 в день)",
            f"🔗 +{LINK_BONUS} 🪙 разово за привязку Telegram к аккаунту сайта",
            f"🤝 Приглашение друзей: +{REF_DAYS_FRIEND} дня Pro другу и +{REF_DAYS_REFERRER} дней Pro тебе "
            "после его первого раунда",
        ]
        if not pro:
            missing = COURSE_PRICE_COINS - coins
            if missing > 0:
                lines += ["", f"До курса навсегда осталось {missing} 🪙."]
            else:
                lines += ["", f"Монет хватает на курс навсегда ({COURSE_PRICE_COINS} 🪙) — нажми кнопку ниже! 🎉"]

        rows: list[list[tuple[str, str]]] = []
        if bi["available"]:
            rows.append([(f"🎁 Забрать бонус +{bi['amount']} 🪙", "m:bonus")])
        if not pro:
            rows.append([(f"💳 Купить курс за {COURSE_PRICE_COINS} 🪙", "m:buy_coins")])
        if not acct.get("email"):
            rows.append([(f"🔗 Привязать сайт (+{LINK_BONUS} 🪙)", "m:link")])
        rows.append([("🤝 Пригласить друзей", "m:ref")])
        rows.append([("🎯 Тренировка", "m:tr"), ("⬅️ В меню", "m:menu")])
        self._show(chat_id, "\n".join(lines), ikb(rows), edit_message_id)

    def _show_link_help(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        acct = self._fresh(acct["id"])
        if acct.get("email"):
            text = (f"🔗 Telegram уже привязан к аккаунту сайта «{acct['username']}».\n\n"
                    "Монеты, курс и прогресс общие на сайте и в боте.")
            kb = ikb([[("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")]])
            self._show(chat_id, text, kb, edit_message_id)
            return
        text = (
            "🔗 Привязка к аккаунту сайта\n\n"
            "1. Зарегистрируйся на сайте и открой «Кошелёк».\n"
            "2. Нажми «Связать Telegram» — сайт покажет код из 6 символов и кнопку, которая откроет бота.\n"
            "3. Если открываешь бота вручную — отправь сюда: /link КОД\n\n"
            f"За привязку начислим +{LINK_BONUS} 🪙. Монеты, курс и прогресс станут общими для сайта и бота."
        )
        kb = ikb([[("💰 Кошелёк", "m:wallet"), ("⬅️ В меню", "m:menu")]])
        self._show(chat_id, text, kb, edit_message_id)

    def _try_link_code(self, acct: dict, chat_id: int, code: str) -> None:
        code = (code or "").strip().upper()
        if not CODE_RE.match(code):
            self._show(chat_id, "⚠️ Код должен состоять из 6 букв и цифр. Пример: /link AB12CD\n\n"
                                "Получить код можно в «Кошельке» на сайте.",
                       ikb([[("🔗 Привязка", "m:link"), ("💰 Кошелёк", "m:wallet")]]))
            return
        try:
            merged = self.storage.link_telegram_by_code(acct["id"], code)
        except StorageError as e:
            self._show(chat_id, f"⚠️ {e.message}",
                       ikb([[("🔗 Привязка", "m:link"), ("💰 Кошелёк", "m:wallet")]]))
            return
        text = (
            f"✅ Telegram привязан к аккаунту «{merged['username']}»!\n\n"
            f"🎁 Начислено +{LINK_BONUS} 🪙 за привязку.\n"
            f"💰 Баланс: {merged['coins']} 🪙.\n\n"
            "Теперь монеты, курс и прогресс общие на сайте и в боте."
        )
        kb = ikb([[("💰 Кошелёк", "m:wallet"), ("🎯 Тренировка", "m:tr")]])
        self._show(chat_id, text, kb)

    def _confirm_buy_coins(self, chat_id: int, acct: dict, message_id: int | None,
                           alert_out: list[str | None]) -> None:
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        if self.storage.is_pro(aid):
            alert_out[0] = "Курс уже открыт — покупать второй раз не нужно."
            self._show_wallet(chat_id, acct, edit_message_id=message_id)
            return
        coins = int(acct["coins"])
        if coins < COURSE_PRICE_COINS:
            alert_out[0] = (f"Не хватает {COURSE_PRICE_COINS - coins} 🪙 до {COURSE_PRICE_COINS}. "
                            "Заходи каждый день за бонусом и отвечай на вопросы — монеты копятся быстро.")
            return
        text = (
            f"💳 Купить курс навсегда за {COURSE_PRICE_COINS} 🪙?\n\n"
            f"Спишется {COURSE_PRICE_COINS} 🪙, останется {coins - COURSE_PRICE_COINS} 🪙.\n\n"
            "Откроется: все 20 тем слов, все 12 времён и микс в боте без дневного лимита, "
            "все 22 урока и сохранение прогресса на сайте. Навсегда."
        )
        kb = ikb([
            [("✅ Да, открыть курс", "m:buy_coins_yes")],
            [("⬅️ Отмена", "m:wallet")],
        ])
        self._show(chat_id, text, kb, message_id)

    def _buy_course_with_coins(self, chat_id: int, acct: dict, message_id: int | None) -> str | None:
        try:
            updated = self.storage.purchase_course_coins(acct["id"])
        except StorageError as e:
            return e.message
        if not updated:
            return "Не удалось открыть курс. Попробуй ещё раз."
        self._show_course_unlocked(chat_id, updated, edit_message_id=message_id)
        return f"🎉 Курс открыт навсегда! Списано {COURSE_PRICE_COINS} 🪙."

    def _show_course_unlocked(self, chat_id: int, acct: dict, edit_message_id: int | None = None) -> None:
        text = (
            "🎉 Курс Pro открыт навсегда!\n\n"
            f"Списано {COURSE_PRICE_COINS} 🪙 · осталось {acct['coins']} 🪙.\n"
            f"Курс активен до {fmt_date(acct['pro_until'])}.\n\n"
            "Теперь доступны все 20 тем слов, все 12 времён и микс без дневного лимита — "
            "а на сайте открыты все 22 урока курса."
        )
        kb = ikb([
            [("🎯 Тренировка", "m:tr"), ("💰 Кошелёк", "m:wallet")],
            [("📊 Профиль", "m:prof")],
        ])
        self._show(chat_id, text, kb, edit_message_id)

    # ------------------------------------------------------------ тренировка
    def _purge_sessions(self) -> None:
        if len(SESSIONS) > 3000:
            cutoff = time.time() - 6 * 3600
            for sid in [k for k, s in SESSIONS.items() if s.created_at < cutoff]:
                SESSIONS.pop(sid, None)

    def _new_sid(self) -> str:
        while True:
            sid = "".join(self.rng.choice(string.ascii_lowercase + string.digits) for _ in range(6))
            if sid not in SESSIONS:
                return sid

    def _start_topic(self, acct: dict, chat_id: int, topic_id: str,
                     edit_message_id: int | None = None) -> None:
        topic = self.content.topics.get(topic_id)
        if topic is None:
            self._show_main(chat_id, {"first_name": acct.get("username")}, acct, edit_message_id)
            return
        acct = self._fresh(acct["id"])
        aid = acct["id"]
        is_pro = self.storage.is_pro(aid)
        if not topic.free and not is_pro:
            self._show_pro(chat_id, acct, edit_message_id, locked_title=topic.title)
            return
        if is_pro:
            size, capped = topic.round_size, False
        else:
            left = self._free_left(aid)
            if left == 0:
                self._show_limit(chat_id, acct, edit_message_id)
                return
            size = min(topic.round_size, left)
            capped = size < topic.round_size

        questions = self.content.build_round(topic_id, size=size, rng=self.rng)
        sid = self._new_sid()
        sess = Session(sid=sid, account_id=aid, topic_id=topic_id, questions=questions, capped=capped)
        SESSIONS[sid] = sess
        self._purge_sessions()
        self._show(chat_id, self._question_text(sess), self._question_kb(sess), edit_message_id)

    def _question_text(self, s: Session) -> str:
        t = self.content.topics[s.topic_id]
        q = s.questions[s.idx]
        return f"{t.icon} {t.title} · вопрос {s.idx + 1} из {len(s.questions)}\n\n{q.text}"

    def _question_kb(self, s: Session) -> dict:
        q = s.questions[s.idx]
        return ikb([[(opt, f"a:{s.sid}:{i}")] for i, opt in enumerate(q.options)])

    def _on_answer(self, acct: dict, chat_id: int, message_id: int, sid: str, idx: int) -> None:
        aid = acct["id"]
        s = SESSIONS.get(sid)
        if not s or s.account_id != aid:
            self._show_main(chat_id, {"first_name": acct.get("username")}, acct, edit_message_id=message_id)
            return
        if s.answered:
            return
        q = s.questions[s.idx]
        day = today_local().isoformat()

        # Защита от обхода лимита через несколько параллельных раундов
        if not self.storage.is_pro(aid) and self.storage.answers_today(aid, day) >= FREE_DAILY:
            SESSIONS.pop(sid, None)
            self._show_limit(chat_id, acct, edit_message_id=message_id)
            return

        ok = (0 <= idx < len(q.options)) and (idx == q.answer)
        s.answered = True
        s.results.append(ok)
        if ok:
            s.correct += 1
        self.storage.record_answer(aid, s.topic_id, ok, day)

        earned = self.storage.reward_correct_answer(aid, day) if ok else 0
        s.coins_earned += earned

        correct_text = q.options[q.answer]
        head = "✅ Верно!" if ok else f"❌ Неверно. Правильный ответ: {correct_text}"
        shown = q.text.replace("___", correct_text) if "___" in q.text else q.text
        lines = [head, "", shown]
        if q.explanation:
            lines += ["", f"💡 {q.explanation}"]
        lines += ["", f"Счёт: {s.correct} из {s.idx + 1}"]
        if earned > 0:
            lines.append(f"🪙 +{earned} {coins_word(earned)}")
        is_last = s.idx + 1 >= len(s.questions)
        kb = ikb([[(("🏁 Итоги" if is_last else "➡️ Дальше"), f"n:{sid}")]])
        self._show(chat_id, "\n".join(lines), kb, edit_message_id=message_id)

    def _on_next(self, acct: dict, chat_id: int, message_id: int, sid: str) -> None:
        s = SESSIONS.get(sid)
        if not s or s.account_id != acct["id"]:
            self._show_main(chat_id, {"first_name": acct.get("username")}, acct, edit_message_id=message_id)
            return
        if not s.answered:
            return
        if s.idx + 1 < len(s.questions):
            s.idx += 1
            s.answered = False
            self._show(chat_id, self._question_text(s), self._question_kb(s), edit_message_id=message_id)
        else:
            self._finish_round(chat_id, message_id, s)

    def _finish_round(self, chat_id: int, message_id: int, s: Session) -> None:
        SESSIONS.pop(s.sid, None)
        aid = s.account_id
        topic = self.content.topics[s.topic_id]
        total = len(s.questions)
        pct = round(s.correct * 100 / total) if total else 0
        marks = "".join("✅" if r else "❌" for r in s.results)
        stats = self.storage.stats(aid, today_local())
        acct = self._fresh(aid)
        pro = self.storage.is_pro(aid)

        lines = ["🏁 Раунд завершён!", "", f"Тема: {topic.title}", f"Результат: {s.correct} из {total} ({pct}%)", marks]
        if s.correct == total:
            lines.append("Идеально! 🔥")
        if s.coins_earned > 0:
            lines.append(f"🪙 Заработано за раунд: +{s.coins_earned} {coins_word(s.coins_earned)} (баланс: {acct['coins']} 🪙)")
        lines.append("")

        if pro:
            kb_rows = [
                [("🔁 Ещё раунд", f"s:{s.topic_id}")],
                [("🎯 К тренировке", "m:tr"), ("💰 Кошелёк", "m:wallet")],
            ]
        else:
            left = self._free_left(aid)
            if left == 0:
                lines.append(f"🎁 Бесплатные вопросы на сегодня закончились ({FREE_DAILY}/{FREE_DAILY}).")
                lines.append(f"Завтра лимит обновится — или 💎 курс Pro без лимита за {PRO_PRICE_STARS} ⭐ "
                             f"либо за {COURSE_PRICE_COINS} 🪙 навсегда.")
                kb_rows = [
                    [("💎 Открыть курс Pro", "m:pro")],
                    [("🎯 К тренировке", "m:tr"), ("💰 Кошелёк", "m:wallet")],
                ]
            else:
                lines.append(f"🎁 Бесплатно сегодня осталось вопросов: {left} из {FREE_DAILY}.")
                kb_rows = [
                    [("🔁 Ещё раунд", f"s:{s.topic_id}")],
                    [("🎯 К тренировке", "m:tr"), ("💰 Кошелёк", "m:wallet")],
                ]
        lines.append(
            f"🔥 Серия дней: {stats.streak} · всего ответов: {stats.total} · точность {stats.accuracy}%"
        )
        # Реферальный бонус пригласившему — один раз, после первого завершённого раунда друга
        reward = self.storage.reward_referrer_on_round(aid, REF_DAYS_REFERRER)
        if reward:
            lines.append(
                f"🤝 Пригласивший тебя друг получил +{reward['days']} {days_word(reward['days'])} Pro — спасибо!"
            )
        self._show(chat_id, "\n".join(lines), ikb(kb_rows), edit_message_id=message_id)
        if reward:
            self._notify_referrer_reward(reward)

    # ------------------------------------------------------------ платежи Stars
    def _send_invoice(self, chat_id: int) -> None:
        self.api.call(
            "sendInvoice",
            chat_id=chat_id,
            title=f"Курс English Trainer Pro — {PRO_DAYS} дней",
            description=(
                "Все 20 тем слов (1000 слов), все 12 времён и миксы, без дневного лимита в боте "
                f"+ все 22 урока курса на сайте. Срок действия — {PRO_DAYS} дней с момента оплаты."
            ),
            payload=INVOICE_PAYLOAD,
            provider_token="",
            currency="XTR",
            prices=[{"label": f"Курс Pro на {PRO_DAYS} дней", "amount": PRO_PRICE_STARS}],
        )

    def _on_pre_checkout(self, pcq: dict) -> None:
        ok = pcq.get("currency") == "XTR" and pcq.get("invoice_payload") == INVOICE_PAYLOAD
        if ok:
            self.api.call("answerPreCheckoutQuery", pre_checkout_query_id=pcq["id"], ok=True)
        else:
            self.api.call(
                "answerPreCheckoutQuery",
                pre_checkout_query_id=pcq["id"],
                ok=False,
                error_message="Счёт устарел. Откройте меню и попробуйте ещё раз.",
            )

    def _on_successful_payment(self, chat_id: int, user: dict, acct: dict, sp: dict) -> None:
        if sp.get("currency") != "XTR" or sp.get("invoice_payload") != INVOICE_PAYLOAD:
            log.warning("Неожиданный платёж: %s", sp)
            return
        amount = int(sp.get("total_amount") or 0)
        charge_id = str(sp.get("telegram_payment_charge_id") or f"noid-{user['id']}-{time.time()}")
        until, is_new = self.storage.extend_pro(acct["id"], PRO_DAYS, charge_id, amount)
        if is_new:
            log.info("Оплата Pro: account=%s tg=%s amount=%s⭐ charge=%s until=%s",
                     acct["id"], user["id"], amount, charge_id, fmt_date(until))
        text = (
            f"✅ Оплата получена: {amount} ⭐\n\n"
            f"Курс Pro активен до {fmt_date(until)}.\n"
            "Все 20 тем слов, 12 времён и микс открыты, дневной лимит снят, уроки на сайте доступны.\n\n"
            "Приятной тренировки!"
        )
        kb = ikb([[("🎯 Тренировка", "m:tr"), ("📊 Профиль", "m:prof")]])
        self._show(chat_id, text, kb)

    # ------------------------------------------------------------ админ
    def _show_admin_stats(self, chat_id: int) -> None:
        s = self.storage.admin_stats()
        text = (
            "📈 Статистика\n\n"
            f"👥 Аккаунтов: {s['accounts']} (привязано к сайту: {s['linked']})\n"
            f"💎 Курс открыт: {s['pro']}\n"
            f"🔥 Активных за 24 часа: {s['active_24h']}\n"
            f"📝 Ответов всего: {s['answers']}\n"
            f"💳 Платежей: {s['payments']} · Stars: {s['stars']}\n"
            f"🪙 Монет в обращении: {s['coins_in_circulation']}\n"
            f"🤝 Рефералы: {s['referrals_total']} (завершили первый раунд: {s['referrals_rewarded']}) · "
            f"дней Pro выдано: {s['ref_pro_days']}"
        )
        self.api.call("sendMessage", chat_id=chat_id, text=text)


# ============================== запуск ==============================
def load_token() -> str:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token and TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
    return token


def cmd_check() -> None:
    """Самопроверка без токена: контент, темы, примеры вопросов."""
    c = Content()
    print(f"Тем: {len(c.topics)} · слов: {len(c.words)} · глаголов: {len(c.irregular)} · времён: {len(c.tenses)}")
    print("Бесплатные темы:", ", ".join(t.title for t in c.free_topics()))
    print(f"Экономика: бонус дня {DAILY_BASE}–{MAX_DAILY_BONUS} 🪙 · +{COIN_PER_CORRECT} 🪙 за ответ "
          f"(до {DAILY_COIN_CAP}/день) · +{LINK_BONUS} 🪙 за привязку · курс {COURSE_PRICE_COINS} 🪙 или {PRO_PRICE_STARS} ⭐")
    for tid in ("irr", "w_lyudi-i-semya", "t_present-simple"):
        q = c.build_round(tid, size=1, rng=random.Random(7))[0]
        print(f"\n[{tid}] {q.text}")
        print("  " + " | ".join(("* " if i == q.answer else "") + o for i, o in enumerate(q.options)))
    print("\nОК. Для запуска создай token.txt (или переменную BOT_TOKEN) и выполни: python bot.py")


def run_polling() -> None:
    token = load_token()
    if not token:
        print(
            "Не найден токен бота.\n"
            "1) Создай бота у @BotFather и скопируй токен.\n"
            f"2) Сохрани его в файл {TOKEN_FILE}\n"
            "3) Запусти: python bot.py"
        )
        sys.exit(1)

    # Синхронизация состояния с GitHub (только для запуска в Actions: STATE_SYNC=1).
    # Важно: сначала pull(), и только потом открываем Storage — если состояние
    # не загрузилось или не расшифровалось, не стартуем с чистой базой.
    sync = None
    had_state = False
    if os.environ.get("STATE_SYNC", "").strip().lower() in ("1", "true", "yes"):
        from state_sync import StateSync, StateSyncError
        try:
            sync = StateSync(DB_FILE)
            had_state = sync.pull()
        except StateSyncError as exc:
            log.error("Не удалось загрузить состояние бота: %s", exc)
            sys.exit(1)

    content = Content()
    storage = Storage(cfg.DB_FILE)
    api = Api(token)

    me = api.call("getMe")
    if not me.get("ok"):
        print("Не удалось подключиться к Telegram:", me.get("description"))
        sys.exit(1)
    username = me["result"].get("username")

    # На случай, если раньше был установлен вебхук
    api.call("deleteWebhook", drop_pending_updates=False)
    api.call("setMyCommands", commands=[
        {"command": "start", "description": "Главное меню"},
        {"command": "menu", "description": "Меню"},
        {"command": "wallet", "description": "Кошелёк и монеты"},
        {"command": "bonus", "description": "Забрать ежедневный бонус"},
        {"command": "ref", "description": "Пригласить друзей и получить Pro"},
        {"command": "link", "description": "Привязать аккаунт сайта"},
        {"command": "pro", "description": "Курс Pro"},
        {"command": "help", "description": "Как всё устроено"},
    ])

    bot = Bot(api, content, storage, admin_id=ADMIN_ID, bot_username=username)
    if sync is not None:
        sync.start(storage, push_initial=not had_state)
    log.info("Бот @%s запущен. Курс: %s ⭐/%s дн. или %s 🪙; бесплатный лимит: %s/день; "
             "рефералы: +%s дней другу, +%s дней пригласившему",
             username, PRO_PRICE_STARS, PRO_DAYS, COURSE_PRICE_COINS, FREE_DAILY,
             REF_DAYS_FRIEND, REF_DAYS_REFERRER)

    raw_run_seconds = os.environ.get("BOT_RUN_SECONDS", "").strip()
    run_seconds = int(raw_run_seconds) if raw_run_seconds.isdigit() else 0
    deadline = time.time() + run_seconds if run_seconds > 0 else None

    offset: int | None = None
    try:
        while True:
            if deadline is not None and time.time() >= deadline:
                log.info("Время работы рана истекло — завершаемся, следующий запуск подхватит состояние")
                break
            poll_timeout = 25
            if deadline is not None:
                poll_timeout = max(1, min(25, int(deadline - time.time())))
            resp = api.call(
                "getUpdates", offset=offset, timeout=poll_timeout,
                allowed_updates=["message", "callback_query", "pre_checkout_query"],
            )
            if not resp.get("ok"):
                if "409" in str(resp.get("description", "")):
                    api.call("deleteWebhook", drop_pending_updates=False)
                time.sleep(3)
                continue
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    bot.handle_update(upd)
                except Exception:
                    log.exception("Ошибка обработки update %s", upd.get("update_id"))
    finally:
        if sync is not None:
            sync.stop()


if __name__ == "__main__":
    if "--check" in sys.argv:
        cmd_check()
    else:
        try:
            run_polling()
        except KeyboardInterrupt:
            print("\nБот остановлен.")
