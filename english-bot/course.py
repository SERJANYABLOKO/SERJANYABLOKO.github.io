# -*- coding: utf-8 -*-
"""Структура курса «Английский по полочкам» для сайта.

Курс собирается из тех же данных, что использует бот (правила + времена).
"""
from __future__ import annotations

from dataclasses import dataclass

from content import Content

# Уроки, открытые для всех без покупки курса
FREE_LESSONS = frozenset({"r_to-be", "r_articles", "t_present-simple"})

MODULES_SPEC = [
    {
        "id": "basics",
        "title": "Модуль 1. Фундамент",
        "subtitle": "Правила, без которых не собрать ни одного предложения.",
        "lessons": [
            ("rule", "to-be"), ("rule", "articles"), ("rule", "word-order"),
            ("rule", "do-does"), ("rule", "third-person-s"), ("rule", "modals"),
        ],
    },
    {
        "id": "present",
        "title": "Модуль 2. Present",
        "subtitle": "Настоящее время: привычки, процессы и результаты.",
        "lessons": [
            ("tense", "present-simple"), ("tense", "present-continuous"),
            ("tense", "present-perfect"), ("tense", "present-perfect-continuous"),
            ("rule", "ing-form"),
        ],
    },
    {
        "id": "past",
        "title": "Модуль 3. Past",
        "subtitle": "Прошлое: факты, процессы, предпрошедшее и неправильные глаголы.",
        "lessons": [
            ("tense", "past-simple"), ("tense", "past-continuous"),
            ("tense", "past-perfect"), ("tense", "past-perfect-continuous"),
            ("rule", "irregular-verbs"), ("rule", "perfect-vs-past"),
        ],
    },
    {
        "id": "future",
        "title": "Модуль 4. Future",
        "subtitle": "Будущее: планы, процессы, завершённость и слова-подсказки.",
        "lessons": [
            ("tense", "future-simple"), ("tense", "future-continuous"),
            ("tense", "future-perfect"), ("tense", "future-perfect-continuous"),
            ("rule", "signal-words"),
        ],
    },
]


@dataclass
class Lesson:
    key: str
    kind: str          # rule | tense
    ref: str
    module_id: str
    title: str
    subtitle: str
    minutes: int
    free: bool


@dataclass
class Module:
    id: str
    title: str
    subtitle: str
    lessons: list[Lesson]


def build_course(c: Content) -> list[Module]:
    modules: list[Module] = []
    for spec in MODULES_SPEC:
        lessons: list[Lesson] = []
        for kind, ref in spec["lessons"]:
            if kind == "rule":
                r = c.rules_by_key[ref]
                key = f"r_{ref}"
                title, subtitle, minutes = r["title"], r["short"], 5
            else:
                t = c.tenses_by_key[ref]
                key = f"t_{ref}"
                title, subtitle, minutes = t["name"], f'{t["ru"]} — {t["short"]}', 8
            lessons.append(Lesson(
                key=key, kind=kind, ref=ref, module_id=spec["id"],
                title=title, subtitle=subtitle, minutes=minutes,
                free=key in FREE_LESSONS,
            ))
        modules.append(Module(id=spec["id"], title=spec["title"], subtitle=spec["subtitle"], lessons=lessons))
    return modules


def all_lessons(modules: list[Module]) -> list[Lesson]:
    return [lesson for m in modules for lesson in m.lessons]


def lesson_map(modules: list[Module]) -> dict[str, Lesson]:
    return {lesson.key: lesson for lesson in all_lessons(modules)}


def lesson_content(c: Content, lesson: Lesson) -> dict:
    """Содержимое урока для сайта (теория + тест для времён)."""
    if lesson.kind == "rule":
        r = c.rules_by_key[lesson.ref]
        return {
            "type": "rule",
            "title": r["title"],
            "ru": r["ru"],
            "short": r["short"],
            "when": r["when"],
            "formula": r["formula"],
            "table": r.get("table", []),
            "signals": r.get("signals", []),
            "examples": r.get("examples", []),
            "tip": r.get("tip", ""),
            "quiz": [],
        }
    t = c.tenses_by_key[lesson.ref]
    return {
        "type": "tense",
        "title": t["name"],
        "ru": t["ru"],
        "short": t["short"],
        "when": t["when"],
        "formula": t["formula"],
        "table": t.get("table", []),
        "signals": t.get("signals", []),
        "examples": t.get("examples", []),
        "tip": t.get("tip", ""),
        "quiz": [
            {"q": q["q"], "opts": list(q["opts"]), "a": int(q["a"]), "why": q.get("why", "")}
            for q in t.get("quiz", [])
        ],
    }


if __name__ == "__main__":
    c = Content()
    mods = build_course(c)
    ls = all_lessons(mods)
    print(f"Курс: {len(mods)} модуля, {len(ls)} уроков, бесплатных: {sum(1 for x in ls if x.free)}")
    for m in mods:
        print(f"  {m.title}: {len(m.lessons)} уроков")
        for lesson in m.lessons:
            data = lesson_content(c, lesson)
            print(f"    {'★' if lesson.free else ' '} {lesson.key:36} {data['title']} ({len(data['quiz'])} вопр.)")
