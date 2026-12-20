# -*- coding: utf-8 -*-
"""Офлайн-самопроверка бота без токена и без сети: python selftest.py

Подменяет Telegram API фейком и прогоняет основные сценарии:
меню, бонус дня, бесплатный раунд и монеты за ответы, блокировка Pro-темы,
оплата Stars, покупка курса за монеты, привязка сайта по коду, дневной лимит, deep-link.
"""
from __future__ import annotations

import random
import re
import tempfile
import time
import urllib.parse
from pathlib import Path

from bot import (Bot, COURSE_PRICE_COINS, FREE_DAILY, LINK_BONUS, PRO_PRICE_STARS, REF_DAYS_FRIEND,
                 REF_DAYS_REFERRER, SESSIONS, today_local)
from content import Content
from storage import Storage

USER = {"id": 101, "first_name": "Тест", "username": "tester"}
CHAT = {"id": 101, "type": "private"}


class FakeApi:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self._mid = 1000

    def call(self, method: str, **params) -> dict:
        self.calls.append((method, params))
        if method in ("sendMessage", "sendInvoice"):
            self._mid += 1
            return {"ok": True, "result": {"message_id": self._mid}}
        return {"ok": True, "result": True}

    def last(self, method: str) -> dict:
        for m, p in reversed(self.calls):
            if m == method:
                return p
        raise AssertionError(f"Не было вызова {method}")

    def last_text(self, method: str = "editMessageText") -> str:
        return self.last(method).get("text", "")

    def last_alert(self) -> str | None:
        return self.last("answerCallbackQuery").get("text")


def make_bot(tmp: Path) -> tuple[FakeApi, Bot, Storage]:
    SESSIONS.clear()
    api = FakeApi()
    content = Content()
    storage = Storage(tmp / "test.db")
    b = Bot(api, content, storage)
    b.rng = random.Random(123)
    return api, b, storage


def msg(text: str, user: dict = USER, chat: dict | None = None) -> dict:
    chat = chat or {"id": user["id"], "type": "private"}
    return {"message": {"message_id": 1, "chat": chat, "from": user, "text": text}}


def mk_user(uid: int, name: str) -> dict:
    return {"id": uid, "first_name": name, "username": name.lower()}


def cb(data: str, mid: int = 1, user: dict = USER) -> dict:
    return {"callback_query": {"id": "cbq", "from": user, "data": data,
                               "message": {"message_id": mid, "chat": {"id": user["id"], "type": "private"}}}}


def scenarios(api: FakeApi, b: Bot, st: Storage) -> None:
    # 1. /start -> главное меню, бонус доступен
    b.handle_update(msg("/start"))
    text = api.last("sendMessage")["text"]
    assert text.startswith("👋 Привет") and "Бесплатный план" in text, text
    assert "Монеты: 0 🪙" in text and "Доступен ежедневный бонус: +15 🪙" in text, text
    kb = api.last("sendMessage")["reply_markup"]["inline_keyboard"]
    assert any(btn["callback_data"] == "m:bonus" for row in kb for btn in row)

    # 2. Меню тренировки: 3 бесплатные темы + Pro
    b.handle_update(cb("m:tr"))
    kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    datas = [btn["callback_data"] for row in kb for btn in row]
    assert "s:irr" in datas and "s:w_lyudi-i-semya" in datas and "s:t_present-simple" in datas, datas
    assert "m:pro" in datas and "s:t_past-simple" not in datas

    # 3. Ежедневный бонус: +15 монет, повторно не начисляется
    b.handle_update(cb("m:bonus", mid=10))
    assert "+15 монет" in (api.last_alert() or ""), api.last_alert()
    assert "Монеты: 15" in api.last_text("editMessageText")
    acct = st.get_account_by_tg(USER["id"])
    assert acct["coins"] == 15 and acct["bonus_streak"] == 1, acct
    b.handle_update(cb("m:bonus", mid=10))
    assert "уже получен" in (api.last_alert() or "")
    assert st.get_account_by_tg(USER["id"])["coins"] == 15
    # кнопки бонуса больше нет в кошельке
    kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    assert not any(btn["callback_data"] == "m:bonus" for row in kb for btn in row)

    # 4. Полный бесплатный раунд неправильных глаголов (10 вопросов) + монеты за ответы
    b.handle_update(cb("s:irr", mid=55))
    assert "Неправильные глаголы · вопрос 1 из 10" in api.last_text("editMessageText")
    sid = next(iter(SESSIONS))
    for i in range(10):
        s = SESSIONS[sid]
        opts = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
        correct_idx = s.questions[s.idx].answer
        assert opts[correct_idx][0]["callback_data"] == f"a:{sid}:{correct_idx}"
        b.handle_update(cb(f"a:{sid}:{correct_idx}", mid=55))
        text = api.last_text("editMessageText")
        assert text.startswith("✅ Верно!"), text
        assert "🪙 +1 монета" in text, text
        # повторное нажатие не должно менять счёт и начислять монеты
        b.handle_update(cb(f"a:{sid}:{correct_idx}", mid=55))
        b.handle_update(cb(f"n:{sid}", mid=55))
        if i < 9:
            assert f"вопрос {i + 2} из 10" in api.last_text("editMessageText")
    final = api.last_text("editMessageText")
    assert "Раунд завершён!" in final and "10 из 10" in final, final
    assert "Заработано за раунд: +10 монет" in final, final
    assert sid not in SESSIONS
    aid = st.get_account_by_tg(USER["id"])["id"]
    assert st.stats(aid, today_local()).correct == 10
    assert st.get_account(aid)["coins"] == 25, st.get_account(aid)

    # 5. Неверный ответ показывает правильный вариант, монеты не начисляются
    b.handle_update(cb("s:t_present-simple", mid=77))
    sid = next(iter(SESSIONS))
    s = SESSIONS[sid]
    wrong = (s.questions[0].answer + 1) % len(s.questions[0].options)
    b.handle_update(cb(f"a:{sid}:{wrong}", mid=77))
    text = api.last_text("editMessageText")
    assert "❌ Неверно. Правильный ответ:" in text and "💡" in text, text
    assert "🪙" not in text.split("Счёт:")[1], text
    assert st.get_account(aid)["coins"] == 25
    SESSIONS.clear()  # выходим из раунда

    # 6. Pro-тема заблокирована для бесплатного пользователя, видны оба способа оплаты
    b.handle_update(cb("s:t_past-simple", mid=88))
    text = api.last_text("editMessageText")
    assert "English Trainer Pro" in text and "Past Simple" in text, text
    assert f"{COURSE_PRICE_COINS} 🪙" in text
    kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    datas = [btn["callback_data"] for row in kb for btn in row]
    assert "m:buy" in datas and "m:buy_coins" in datas, datas

    # 7. Оплата Stars: pre_checkout -> successful_payment -> Pro активен
    b.handle_update({"pre_checkout_query": {"id": "pcq1", "from": USER, "currency": "XTR",
                                            "total_amount": PRO_PRICE_STARS, "invoice_payload": "pro30"}})
    assert api.last("answerPreCheckoutQuery")["ok"] is True
    b.handle_update(cb("m:buy", mid=88))
    inv = api.last("sendInvoice")
    assert inv["currency"] == "XTR" and inv["provider_token"] == "" and inv["prices"][0]["amount"] == PRO_PRICE_STARS
    paid = {"message": {"message_id": 2, "chat": CHAT, "from": USER, "successful_payment": {
        "currency": "XTR", "total_amount": PRO_PRICE_STARS, "invoice_payload": "pro30",
        "telegram_payment_charge_id": "charge-1", "provider_payment_charge_id": ""}}}
    b.handle_update(paid)
    assert "Оплата получена" in api.last("sendMessage")["text"]
    assert st.is_pro(aid)
    until1 = st.pro_until(aid)
    b.handle_update(paid)  # дубль не продлевает второй раз
    assert st.pro_until(aid) == until1

    # 8. После оплаты Pro-тема открывается, видны все темы
    b.handle_update(cb("s:t_past-simple", mid=90))
    assert "Past Simple · Простое прошлое · вопрос 1 из 4" in api.last_text("editMessageText")
    SESSIONS.clear()
    b.handle_update(cb("m:list_w", mid=91))
    kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    assert sum(1 for row in kb for btn in row if btn["callback_data"].startswith("s:w_")) == 20
    b.handle_update(cb("m:list_t", mid=91))
    kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    assert sum(1 for row in kb for btn in row if btn["callback_data"].startswith("s:t_")) == 12
    assert any(btn["callback_data"] == "s:mix_tenses" for row in kb for btn in row)

    # 9. Deep-link: /start t_present-simple сразу открывает тему
    other = mk_user(202, "Новичок")
    b.handle_update(msg("/start t_present-simple", user=other))
    assert "Present Simple · Простое настоящее · вопрос 1 из 4" in api.last("sendMessage")["text"]
    # deep-link на платную тему -> экран Pro
    b.handle_update(msg("/start w_eda-i-napitki", user=other))
    assert "English Trainer Pro" in api.last("sendMessage")["text"]
    # deep-link pro и wallet
    b.handle_update(msg("/start pro", user=other))
    assert "English Trainer Pro" in api.last("sendMessage")["text"]
    b.handle_update(msg("/start wallet", user=other))
    wallet_text = api.last("sendMessage")["text"]
    assert wallet_text.startswith("💰 Кошелёк") and "Доступно сегодня: +15 🪙" in wallet_text, wallet_text
    SESSIONS.clear()

    # 10. Дневной лимит: 20 ответов -> бесплатные темы закрыты до завтра
    third = mk_user(303, "Лимит")
    b.handle_update(msg("/start", user=third))
    aid3 = st.get_account_by_tg(303)["id"]
    for _ in range(FREE_DAILY):
        st.record_answer(aid3, "irr", True, today_local().isoformat())
    b.handle_update(cb("s:irr", mid=5, user=third))
    text = api.last_text("editMessageText")
    assert "закончились" in text and "Pro" in text, text

    # 11. Раунд урезается по остатку дневного лимита
    fourth = mk_user(404, "Остаток")
    b.handle_update(msg("/start", user=fourth))
    aid4 = st.get_account_by_tg(404)["id"]
    for _ in range(FREE_DAILY - 3):
        st.record_answer(aid4, "irr", True, today_local().isoformat())
    b.handle_update(cb("s:irr", mid=6, user=fourth))
    assert "вопрос 1 из 3" in api.last_text("editMessageText")
    SESSIONS.clear()

    # 12. Покупка курса за монеты: сначала не хватает, потом хватает
    buyer = mk_user(505, "Покупатель")
    b.handle_update(msg("/start", user=buyer))
    aid5 = st.get_account_by_tg(505)["id"]
    st.credit_coins(aid5, 100, "test")
    b.handle_update(cb("m:buy_coins", mid=20, user=buyer))
    alert = api.last_alert() or ""
    assert "Не хватает 400 🪙" in alert, alert
    assert not st.is_pro(aid5)
    st.credit_coins(aid5, 400, "test")  # итого 500
    b.handle_update(cb("m:buy_coins", mid=20, user=buyer))
    text = api.last_text("editMessageText")
    assert f"Купить курс навсегда за {COURSE_PRICE_COINS} 🪙?" in text and "останется 0 🪙" in text, text
    b.handle_update(cb("m:buy_coins_yes", mid=20, user=buyer))
    assert "Курс открыт" in (api.last_alert() or ""), api.last_alert()
    text = api.last_text("editMessageText")
    assert "Курс Pro открыт навсегда" in text and "осталось 0 🪙" in text, text
    assert st.is_pro(aid5) and st.get_account(aid5)["coins"] == 0
    # повторная покупка невозможна
    b.handle_update(cb("m:buy_coins", mid=21, user=buyer))
    assert "уже открыт" in (api.last_alert() or "").lower()
    # платная тема теперь открывается
    b.handle_update(cb("s:t_past-simple", mid=22, user=buyer))
    assert "Past Simple · Простое прошлое · вопрос 1 из 4" in api.last_text("editMessageText")
    SESSIONS.clear()

    # 13. Привязка сайта по deep-link /start link_КОД
    web = st.register_account("webuser", "web@example.com", "secret12")
    link = st.create_link_code(web["id"])
    linker = mk_user(606, "Связка")
    b.handle_update(msg("/start", user=linker))
    b.handle_update(cb("m:bonus", mid=30, user=linker))  # у tg-аккаунта 15 монет
    b.handle_update(msg(f"/start link_{link['code'].lower()}", user=linker))
    text = api.last("sendMessage")["text"]
    assert "Telegram привязан к аккаунту «webuser»" in text, text
    assert f"+{LINK_BONUS} 🪙" in text, text
    merged = st.get_account(web["id"])
    assert merged["tg_id"] == 606 and merged["coins"] == 15 + LINK_BONUS, merged
    assert st.get_account_by_tg(606)["id"] == web["id"]
    b.handle_update(msg("/wallet", user=linker))
    wallet = api.last("sendMessage")["text"]
    assert "Монеты: 65" in wallet and "Аккаунт сайта: webuser" in wallet, wallet
    assert "Привязать сайт" not in wallet

    # 14. Привязка вручную: код сообщением и командой /link, ошибки
    web2 = st.register_account("manual", "m@example.com", "secret12")
    code2 = st.create_link_code(web2["id"])["code"]
    man = mk_user(707, "Ручной")
    b.handle_update(msg(code2.lower(), user=man))
    assert "Telegram привязан к аккаунту «manual»" in api.last("sendMessage")["text"]
    assert st.get_account(web2["id"])["coins"] == LINK_BONUS

    web3 = st.register_account("third", "t@example.com", "secret12")
    code3 = st.create_link_code(web3["id"])["code"]
    third_tg = mk_user(808, "Третий")
    b.handle_update(msg(f"/link {code3}", user=third_tg))
    assert "Telegram привязан к аккаунту «third»" in api.last("sendMessage")["text"]
    # чужой/просроченный код
    b.handle_update(msg("/link ZZZZZZ", user=mk_user(909, "Ошибка")))
    assert "Код не найден или уже истёк" in api.last("sendMessage")["text"]
    b.handle_update(msg("/link abc", user=mk_user(910, "Короткий")))
    assert "6 букв и цифр" in api.last("sendMessage")["text"]
    # один Telegram — один аккаунт сайта
    b.handle_update(msg(f"/link {st.create_link_code(st.register_account('fourth', 'f@example.com', 'secret12')['id'])['code']}",
                        user=linker))
    assert "уже привязан к аккаунту «webuser»" in api.last("sendMessage")["text"]

    # 15. /link без кода показывает инструкцию
    b.handle_update(msg("/link", user=mk_user(911, "Инструкция")))
    assert "Привязка к аккаунту сайта" in api.last("sendMessage")["text"]

    # 16. Админ-статистика
    admin = mk_user(999, "Админ")
    b.admin_id = 999
    b.handle_update(msg("/stats", user=admin))
    text = api.last("sendMessage")["text"]
    assert "Статистика" in text and "Аккаунтов:" in text and "Монет в обращении" in text, text

    # 17. Реферальная система: личная ссылка и кнопка «Поделиться»
    inviter = mk_user(1111, "Аня")
    b.handle_update(msg("/start", user=inviter))
    inviter_id = st.get_account_by_tg(1111)["id"]
    b.handle_update(cb("m:ref", mid=40, user=inviter))
    ref_text = api.last_text("editMessageText")
    assert "Пригласи друзей" in ref_text and f"+{REF_DAYS_FRIEND} дня Pro" in ref_text, ref_text
    assert f"+{REF_DAYS_REFERRER} дней Pro" in ref_text, ref_text
    m = re.search(r"https://t\.me/chaneltelebot\?start=ref_([A-Z0-9]+)", ref_text)
    assert m, ref_text
    ref_code = m.group(1)
    ref_kb = api.last("editMessageText")["reply_markup"]["inline_keyboard"]
    share_btns = [btn for row in ref_kb for btn in row
                  if btn.get("url", "").startswith("https://t.me/share/url?url=")]
    assert share_btns and ref_code in urllib.parse.unquote(share_btns[0]["url"]), ref_kb
    assert st.get_account(inviter_id)["pro_until"] == 0

    # 18. Новый друг по реферальной ссылке: +3 дня Pro сразу
    friend = mk_user(1112, "Боря")
    now = int(time.time())
    b.handle_update(msg(f"/start ref_{ref_code.lower()}", user=friend))
    welcome = api.last("sendMessage")["text"]
    assert "Добро пожаловать в Serjant Lab, Боря" in welcome and "+3 дня Pro" in welcome, welcome
    assert "Аня" in welcome and "Pro активен до" in welcome, welcome
    friend_id = st.get_account_by_tg(1112)["id"]
    assert abs(st.pro_until(friend_id) - (now + REF_DAYS_FRIEND * 86400)) < 60
    assert st.is_pro(friend_id) and st.pro_until(inviter_id) == 0
    # друг уже с Pro — платные темы открыты
    b.handle_update(cb("s:t_past-simple", mid=41, user=friend))
    assert "Past Simple · Простое прошлое · вопрос 1 из 4" in api.last_text("editMessageText")
    SESSIONS.clear()

    # 19. Друг завершает первый раунд → пригласивший получает +5 дней Pro и уведомление
    b.handle_update(cb("s:irr", mid=42, user=friend))
    sid = next(iter(SESSIONS))
    for i in range(10):
        s = SESSIONS[sid]
        correct_idx = s.questions[s.idx].answer
        b.handle_update(cb(f"a:{sid}:{correct_idx}", mid=42, user=friend))
        b.handle_update(cb(f"n:{sid}", mid=42, user=friend))
    final = api.last_text("editMessageText")
    assert "Раунд завершён!" in final and "Пригласивший тебя друг получил +5 дней Pro" in final, final
    inviter_until_1 = st.pro_until(inviter_id)
    assert abs(inviter_until_1 - (int(time.time()) + REF_DAYS_REFERRER * 86400)) < 60
    note = api.last("sendMessage")
    assert note["chat_id"] == 1111 and "Твой друг завершил первый раунд" in note["text"], note
    assert "+5 дней Pro" in note["text"], note
    # статистика пригласившего
    b.handle_update(cb("m:ref", mid=43, user=inviter))
    ref_text2 = api.last_text("editMessageText")
    assert "Пришло друзей: 1" in ref_text2 and "Завершили первый раунд: 1" in ref_text2, ref_text2
    assert "Ты заработал(а): +5 дней Pro" in ref_text2 and "Боря" in ref_text2, ref_text2

    # 20. Повторный раунд друга не начисляет бонус повторно
    b.handle_update(cb("s:irr", mid=44, user=friend))
    sid = next(iter(SESSIONS))
    for i in range(10):
        s = SESSIONS[sid]
        correct_idx = s.questions[s.idx].answer
        b.handle_update(cb(f"a:{sid}:{correct_idx}", mid=44, user=friend))
        b.handle_update(cb(f"n:{sid}", mid=44, user=friend))
    assert "Пригласивший тебя друг получил" not in api.last_text("editMessageText")
    assert st.pro_until(inviter_id) == inviter_until_1

    # 21. Существующий пользователь по чужой ссылке не привязывается; своя ссылка — подсказка
    other_user = mk_user(1113, "Вера")
    b.handle_update(msg("/start", user=other_user))
    other_id = st.get_account_by_tg(1113)["id"]
    b.handle_update(msg(f"/start ref_{ref_code}", user=other_user))
    text_existing = api.last("sendMessage")["text"]
    assert "только для новых пользователей" in text_existing, text_existing
    assert st.get_account(other_id)["referred_by"] is None
    assert st.referral_stats(inviter_id)["total"] == 1
    b.handle_update(msg(f"/start ref_{st.get_ref_code(other_id)}", user=other_user))
    assert "Это твоя собственная ссылка" in api.last("sendMessage")["text"]

    # 22. Неизвестный код: новый пользователь просто попадает в меню
    stranger = mk_user(1114, "Гость")
    b.handle_update(msg("/start ref_ZZZZZZZ", user=stranger))
    assert api.last("sendMessage")["text"].startswith("👋 Привет"), api.last("sendMessage")["text"]
    assert st.get_account_by_tg(1114)["referred_by"] is None

    # 23. Команда /ref и статистика в админке
    b.handle_update(msg("/ref", user=inviter))
    assert "Твоя личная ссылка" in api.last("sendMessage")["text"]
    b.handle_update(msg("/stats", user=admin))
    stats_text = api.last("sendMessage")["text"]
    assert "Рефералы: 1" in stats_text and "дней Pro выдано: 8" in stats_text, stats_text


def state_sync_scenarios(tmp: Path) -> None:
    """Синхронизация состояния: снимок базы, «загрузка на GitHub» и восстановление."""
    from state_sync import StateSync

    class FakeState:
        def __init__(self):
            self.stored: bytes | None = None
            self.uploads = 0

        def download(self):
            return self.stored

        def encrypt(self, plain: bytes) -> bytes:
            return b"ENC:" + plain[::-1]

        def decrypt(self, enc: bytes) -> bytes:
            return enc[4:][::-1]

        def upload(self, enc: bytes) -> None:
            self.stored = enc
            self.uploads += 1

    fake = FakeState()
    db1 = tmp / "sync1" / "bot.db"
    sync = StateSync(db1, state=fake, interval=60)
    assert sync.pull() is False
    st = Storage(db1)
    acct = st.create_tg_account({"id": 9001, "first_name": "Синк", "username": "sync"})
    sync.start(st, push_initial=True)
    try:
        assert fake.uploads == 1 and fake.stored and fake.stored.startswith(b"ENC:")
        st.credit_coins(acct["id"], 7, "test")
        assert sync.push_if_changed() is True and fake.uploads == 2
        assert sync.push_if_changed() is False  # без изменений повторно не отправляем
    finally:
        sync.stop(final_push=True)
        st.conn.close()
    assert fake.uploads == 2

    # «новый раннер»: пустая папка, база восстанавливается из сохранённого состояния
    db2 = tmp / "sync2" / "bot.db"
    sync2 = StateSync(db2, state=fake, interval=60)
    assert sync2.pull() is True
    st2 = Storage(db2)
    try:
        restored = st2.get_account_by_tg(9001)
        assert restored is not None and restored["coins"] == 7, restored
    finally:
        st2.conn.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        api, b, st = make_bot(tmp)
        try:
            scenarios(api, b, st)
        finally:
            st.conn.close()
        state_sync_scenarios(tmp)
    print("selftest.py: все сценарии прошли ✅")


if __name__ == "__main__":
    main()
