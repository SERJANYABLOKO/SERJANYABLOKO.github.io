# -*- coding: utf-8 -*-
"""Контент и генератор вопросов для тренажёра английского.

Используется и ботом (bot.py), и генератором сайта (make_site.py).
Только стандартная библиотека Python 3.10+.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

# Бесплатные темы (всё остальное — Pro)
FREE_WORD_CAT = "Люди и семья"
FREE_TENSE_KEY = "present-simple"

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify(text: str) -> str:
    """«Еда и напитки» -> «eda-i-napitki», «Техника и IT» -> «tehnika-i-it»."""
    out: list[str] = []
    for ch in text.lower():
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch in " -_/":
            out.append("-")
    slug = "".join(out)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


@dataclass
class Question:
    text: str
    options: list[str]
    answer: int          # индекс правильного варианта в options
    explanation: str = ""


@dataclass
class Topic:
    id: str              # совпадает с payload deep-link: irr, w_<slug>, t_<key>, mix_tenses
    title: str           # заголовок в сообщении
    button: str          # подпись кнопки в меню
    group: str           # irregular | words | tenses | mix
    free: bool
    icon: str
    round_size: int
    kind: str            # irr | words | tense | mix
    ref: str = ""        # категория слов или ключ времени


class Content:
    def __init__(self, data_dir: str | Path = DATA_DIR):
        d = Path(data_dir)
        self.words: list[dict] = json.loads((d / "words.json").read_text(encoding="utf-8"))
        self.irregular: list[dict] = json.loads((d / "irregular.json").read_text(encoding="utf-8"))["verbs"]
        self.tenses: list[dict] = json.loads((d / "tenses.json").read_text(encoding="utf-8"))["tenses"]
        self.rules: list[dict] = json.loads((d / "rules.json").read_text(encoding="utf-8"))["rules"]

        self.cats: list[str] = []
        for w in self.words:
            if w["cat"] not in self.cats:
                self.cats.append(w["cat"])
        self.cat_slug = {c: slugify(c) for c in self.cats}
        self.slug_cat = {s: c for c, s in self.cat_slug.items()}
        self.tenses_by_key = {t["key"]: t for t in self.tenses}
        self.rules_by_key = {r["key"]: r for r in self.rules}

        # индексы для быстрых выборок
        self._by_cat: dict[str, list[dict]] = {c: [w for w in self.words if w["cat"] == c] for c in self.cats}
        self._eligible_irregular = [v for v in self.irregular if self._irr_kinds(v)]

        self.topics: dict[str, Topic] = self._build_topics()

    # ------------------------------------------------------------------ темы
    def _build_topics(self) -> dict[str, Topic]:
        topics: dict[str, Topic] = {}
        topics["irr"] = Topic(
            id="irr", title="Неправильные глаголы", button="Неправильные глаголы",
            group="irregular", free=True, icon="🔤", round_size=10, kind="irr",
        )
        for c in self.cats:
            slug = self.cat_slug[c]
            topics["w_" + slug] = Topic(
                id="w_" + slug, title=f"Слова · {c}", button=c,
                group="words", free=(c == FREE_WORD_CAT), icon="📚",
                round_size=10, kind="words", ref=c,
            )
        for t in self.tenses:
            topics["t_" + t["key"]] = Topic(
                id="t_" + t["key"], title=f'{t["name"]} · {t["ru"]}', button=t["name"],
                group="tenses", free=(t["key"] == FREE_TENSE_KEY), icon="⏳",
                round_size=len(t.get("quiz", [])) or 4, kind="tense", ref=t["key"],
            )
        topics["mix_tenses"] = Topic(
            id="mix_tenses", title="Микс времён", button="Микс времён",
            group="mix", free=False, icon="🎲", round_size=10, kind="mix",
        )
        return topics

    def free_topics(self) -> list[Topic]:
        return [t for t in self.topics.values() if t.free]

    def word_topics(self) -> list[Topic]:
        return [t for t in self.topics.values() if t.group == "words"]

    def tense_topics(self) -> list[Topic]:
        return [t for t in self.topics.values() if t.group == "tenses"]

    # ------------------------------------------------------------- вопросы
    def build_round(self, topic_id: str, size: int | None = None,
                    rng: random.Random | None = None) -> list[Question]:
        rng = rng or random.Random()
        t = self.topics[topic_id]
        n = min(size or t.round_size, t.round_size)
        if t.kind == "irr":
            qs = self._irregular_questions(n, rng)
        elif t.kind == "words":
            qs = self._word_questions(t.ref, n, rng)
        elif t.kind == "tense":
            qs = self._tense_questions(t.ref, n, rng)
        elif t.kind == "mix":
            qs = self._mix_questions(n, rng)
        else:  # pragma: no cover
            raise ValueError(f"Неизвестный тип темы: {t.kind}")
        _validate(qs)
        return qs

    # --- слова
    def _word_questions(self, cat: str, n: int, rng: random.Random) -> list[Question]:
        pool = self._by_cat[cat]
        targets = rng.sample(pool, min(n, len(pool)))
        out: list[Question] = []
        for w in targets:
            ru2en = rng.random() < 0.45
            if ru2en:
                correct = w["word"]
                distractors: list[str] = []
                for x in rng.sample(pool, len(pool)):
                    if len(distractors) == 3:
                        break
                    if x["ru"].lower() == w["ru"].lower():
                        continue  # перевод-синоним тоже был бы верным ответом
                    if x["word"].lower() == correct.lower() or x["word"] in distractors:
                        continue
                    distractors.append(x["word"])
                text = f'Как сказать «{w["ru"]}» по-английски?'
            else:
                correct = w["ru"]
                distractors = []
                for x in rng.sample(pool, len(pool)):
                    if len(distractors) == 3:
                        break
                    if x["ru"].lower() == correct.lower() or x["ru"] in distractors:
                        continue
                    distractors.append(x["ru"])
                text = f'Как переводится слово «{w["word"]}»?'
            options = _shuffled_with_correct(correct, distractors, rng)
            why = f'{w["word"]} — {w["ru"]}'
            if w.get("v2"):
                why += f' · формы: {w["v2"]}, {w["v3"]}'
            out.append(Question(text=text, options=options, answer=options.index(correct), explanation=why))
        return out

    # --- неправильные глаголы
    @staticmethod
    def _irr_kinds(v: dict) -> list[str]:
        ks = []
        if v["v2"] != v["v1"]:
            ks.append("v2")
        if v["v3"] != v["v1"]:
            ks.append("v3")
        if v["v2"] != v["v1"] or v["v3"] != v["v1"]:
            ks.append("v1")
        return ks

    def _irregular_questions(self, n: int, rng: random.Random) -> list[Question]:
        verbs = self.irregular
        targets = rng.sample(self._eligible_irregular, min(n, len(self._eligible_irregular)))
        out: list[Question] = []
        for v in targets:
            kind = rng.choice(self._irr_kinds(v))
            if kind == "v2":
                correct = v["v2"]
                same = [v["v1"], v["v3"]]
                others = [x["v2"] for x in rng.sample(verbs, len(verbs))]
                text = f'Какая форма Past Simple (V2) у глагола «{v["v1"]}» ({v["ru"]})?'
            elif kind == "v3":
                correct = v["v3"]
                same = [v["v1"], v["v2"]]
                others = [x["v3"] for x in rng.sample(verbs, len(verbs))]
                text = f'Какая форма Past Participle (V3) у глагола «{v["v1"]}» ({v["ru"]})?'
            else:  # v1
                correct = v["v1"]
                same = []
                others = [x["v1"] for x in rng.sample(verbs, len(verbs))]
                text = f'Какой глагол имеет формы «{v["v2"]} — {v["v3"]}» ({v["ru"]})?'
            distractors: list[str] = []
            for cand in same + others:
                if len(distractors) == 3:
                    break
                if cand.lower() == correct.lower() or cand in distractors:
                    continue
                distractors.append(cand)
            options = _shuffled_with_correct(correct, distractors, rng)
            why = f'{v["v1"]} — {v["v2"]} — {v["v3"]} ({v["ru"]})'
            out.append(Question(text=text, options=options, answer=options.index(correct), explanation=why))
        return out

    # --- времена
    def _tense_questions(self, key: str, n: int, rng: random.Random) -> list[Question]:
        t = self.tenses_by_key[key]
        pool = t.get("quiz", [])
        picked = rng.sample(pool, min(n, len(pool)))
        return [
            Question(
                text=f'Заполни пропуск: {q["q"]}',
                options=list(q["opts"]),
                answer=int(q["a"]),
                explanation=q.get("why", ""),
            )
            for q in picked
        ]

    def _mix_questions(self, n: int, rng: random.Random) -> list[Question]:
        pool: list[tuple[dict, dict]] = [
            (t, q) for t in self.tenses for q in t.get("quiz", [])
        ]
        picked = rng.sample(pool, min(n, len(pool)))
        return [
            Question(
                text=f'Заполни пропуск: {q["q"]}',
                options=list(q["opts"]),
                answer=int(q["a"]),
                explanation=f'{t["name"]}: {q.get("why", "")}',
            )
            for t, q in picked
        ]


def _shuffled_with_correct(correct: str, distractors: list[str], rng: random.Random) -> list[str]:
    options = [correct] + distractors
    rng.shuffle(options)
    return options


def _validate(qs: list[Question]) -> None:
    """Ловит битые данные ещё на этапе генерации."""
    for q in qs:
        if not (0 <= q.answer < len(q.options)):
            raise ValueError(f"Некорректный индекс ответа: {q}")
        if len({o.strip().lower() for o in q.options}) != len(q.options):
            raise ValueError(f"Повторяющиеся варианты ответа: {q.options}")


if __name__ == "__main__":
    # Быстрая самопроверка: python content.py
    c = Content()
    print(f"Тем: {len(c.topics)} · слов: {len(c.words)} · глаголов: {len(c.irregular)} · времён: {len(c.tenses)}")
    rng = random.Random(42)
    for tid, topic in c.topics.items():
        for _ in range(30):
            round_ = c.build_round(tid, rng=rng)
            assert len(round_) == topic.round_size, (tid, len(round_))
    print("OK: все темы генерируют корректные раунды")
    for tid in ("irr", "w_eda-i-napitki", "t_present-perfect", "mix_tenses"):
        q = c.build_round(tid, size=1, rng=random.Random(1))[0]
        print(f"\n[{tid}] {q.text}\n  " + " | ".join(
            ("* " if i == q.answer else "") + o for i, o in enumerate(q.options)
        ) + f"\n  💡 {q.explanation}")
