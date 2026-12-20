# -*- coding: utf-8 -*-
"""Общие настройки бота, API-сервера и сайта. Меняй значения здесь."""
from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_FILE = DATA_DIR / "bot.db"
DOCS_DIR = BASE_DIR / "docs"
WEB_DIR = BASE_DIR / "web"
TOKEN_FILE = BASE_DIR / "token.txt"

# ----------------------------- Telegram / Stars -----------------------------
PRO_PRICE_STARS = 199        # цена курса (Pro) в звёздах за 30 дней
PRO_DAYS = 30                # срок Stars-подписки
FREE_DAILY = 20              # бесплатных вопросов в боте в день
TZ_OFFSET_HOURS = 3          # часовой пояс сброса дневного лимита (МСК = +3)
INVOICE_PAYLOAD = "pro30"

# ----------------------------- Монеты и курс -----------------------------
COURSE_PRICE_COINS = 500     # цена курса «навсегда» в монетах
COURSE_DAYS = 3650           # «навсегда» = 10 лет
LINK_BONUS = 50              # разовый бонус за привязку Telegram к аккаунту сайта
DAILY_BASE = 15              # ежедневный бонус: база
DAILY_STEP = 5               # прибавка за каждый день серии
DAILY_STREAK_CAP = 5         # максимум шагов серии (15 + 5*5 = 40 монет)
COIN_PER_CORRECT = 1         # монет за верный ответ в боте
DAILY_COIN_CAP = 50          # максимум монет за ответы в день
LINK_CODE_TTL = 900          # срок жизни кода привязки, секунд (15 минут)

# ----------------------------- Реферальная система -----------------------------
# Друг открывает бота по ссылке ref_КОД и сразу получает REF_DAYS_FRIEND дней Pro.
# Пригласивший получает REF_DAYS_REFERRER дней Pro, когда друг завершит первый раунд.
REF_DAYS_REFERRER = 5        # +5 дней Pro пригласившему
REF_DAYS_FRIEND = 3          # +3 дня Pro другу
REF_CODE_LENGTH = 7          # длина реферального кода в ссылке ?start=ref_КОД

# ----------------------------- Веб / API -----------------------------
SESSION_TTL_DAYS = 30
API_PORT = int(os.environ.get("API_PORT", "8787"))
BOT_USERNAME = os.environ.get("BOT_USERNAME", "chaneltelebot").strip().lstrip("@")
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
API_URL = os.environ.get("API_URL", "").rstrip("/")
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
_raw_admin = os.environ.get("ADMIN_ID", "").strip()
ADMIN_ID = int(_raw_admin) if _raw_admin.isdigit() else None

MSK = timezone(timedelta(hours=TZ_OFFSET_HOURS))


def today_local(ts: float | None = None):
    import time
    from datetime import datetime
    return datetime.fromtimestamp(ts if ts is not None else time.time(), MSK).date()


def daily_bonus_for(streak: int) -> int:
    """Сколько монет дадут за ежедневный бонус, если серия станет streak дней."""
    return DAILY_BASE + min(max(int(streak), 1) - 1, DAILY_STREAK_CAP) * DAILY_STEP


MAX_DAILY_BONUS = daily_bonus_for(DAILY_STREAK_CAP + 1)


def bonus_info(acct: dict, today=None) -> dict:
    """Доступен ли ежедневный бонус, сколько дадут и какая сейчас серия."""
    from datetime import datetime, timedelta
    today = today or today_local()
    day, yesterday = today.isoformat(), (today - timedelta(days=1)).isoformat()
    last = acct.get("last_bonus_day") or ""
    streak_now = int(acct.get("bonus_streak") or 0) if last in (day, yesterday) else 0
    if last == day:
        return {"available": False, "claimed_today": True, "streak": streak_now,
                "next_streak": streak_now, "amount": daily_bonus_for(streak_now) if streak_now else 0}
    next_streak = streak_now + 1 if last == yesterday else 1
    return {"available": True, "claimed_today": False, "streak": streak_now,
            "next_streak": next_streak, "amount": daily_bonus_for(next_streak)}

# Подписи операций в истории кошелька
TX_LABELS = {
    "daily_bonus": "Ежедневный бонус",
    "correct_answer": "Монеты за верные ответы",
    "link_bonus": "Бонус за привязку Telegram",
    "course_purchase": "Покупка курса за монеты",
    "test": "Тестовое начисление",
}
