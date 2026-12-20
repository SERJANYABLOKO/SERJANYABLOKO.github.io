# -*- coding: utf-8 -*-
"""Генератор статического SEO-сайта (витрины) для бота-тренажёра.

Запуск:
    python make_site.py --bot my_bot --base-url https://user.github.io/english-bot --out docs

Без --base-url сайт тоже соберётся (для локального просмотра), но без canonical и sitemap.
Всё генерируется из тех же JSON, что использует бот.
"""
from __future__ import annotations

import argparse
import html
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from content import Content

ROOT = Path(__file__).resolve().parent


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def one_line(s) -> str:
    """Схлопывает лишние пробелы и переносы — для meta-описаний."""
    return " ".join(str(s).split())


@dataclass
class Cfg:
    bot: str
    base_url: str
    out: Path
    year: int

    @property
    def bot_url(self) -> str:
        return f"https://t.me/{self.bot}"

    def deep(self, topic: str | None = None) -> str:
        return f"{self.bot_url}?start={topic}" if topic else self.bot_url

    def abs_url(self, rel: str) -> str:
        base = self.base_url.rstrip("/")
        return base + "/" if rel == "index.html" else f"{base}/{rel}"


CSS = r"""
:root{--bg:#f5f6fb;--card:#fff;--text:#181b2a;--muted:#5c6379;--accent:#4f46e5;--accent-dark:#4338ca;--green:#129c6e;--border:#e4e7f1;--radius:16px;--shadow:0 10px 28px rgba(28,33,84,.07)}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.62;font-size:17px}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
img{max-width:100%}
.wrap{max-width:1060px;margin:0 auto;padding:0 20px}
.site-header{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.93);backdrop-filter:blur(8px);border-bottom:1px solid var(--border)}
.header-in{display:flex;align-items:center;gap:14px 20px;min-height:62px;flex-wrap:wrap;padding-top:8px;padding-bottom:8px}
.logo{display:flex;align-items:center;gap:10px;font-weight:800;color:var(--text);font-size:18px;text-decoration:none;white-space:nowrap}
.logo:hover{text-decoration:none}
.logo-mark{display:inline-flex;width:32px;height:32px;border-radius:10px;background:var(--accent);color:#fff;align-items:center;justify-content:center;font-weight:800;font-size:15px}
.nav{display:flex;gap:16px;flex-wrap:wrap;margin-right:auto}
.nav a{color:var(--muted);font-size:15px;font-weight:600}
.nav a.active,.nav a:hover{color:var(--accent);text-decoration:none}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;background:var(--accent);color:#fff;padding:12px 22px;border-radius:12px;font-weight:700;font-size:16px;border:none;cursor:pointer;line-height:1.2;text-align:center}
.btn:hover{background:var(--accent-dark);text-decoration:none;color:#fff}
.btn-light{background:#fff;color:var(--accent)}
.btn-light:hover{background:#eef2ff;color:var(--accent)}
.btn-ghost{background:transparent;color:var(--accent);border:1.5px solid var(--accent)}
.btn-ghost:hover{background:#eef2ff;color:var(--accent)}
.btn-sm{padding:8px 14px;font-size:14px;border-radius:10px}
main{padding:26px 0 60px}
.hero{display:grid;grid-template-columns:1.25fr .9fr;gap:28px;align-items:center;margin:8px 0 36px}
.badge{display:inline-flex;align-items:center;gap:8px;background:#e7f7f0;color:#0b7a54;font-size:13px;font-weight:700;padding:5px 12px;border-radius:999px;margin-bottom:14px}
h1{font-size:clamp(29px,4.8vw,44px);line-height:1.13;margin:0 0 16px;letter-spacing:-.02em}
h1 .h1-sub{display:block;font-size:.52em;font-weight:600;color:var(--muted);letter-spacing:0;margin-top:6px}
h2{font-size:clamp(22px,3vw,30px);line-height:1.2;margin:38px 0 10px;letter-spacing:-.01em}
h3{line-height:1.3}
.lead{font-size:19px;color:var(--muted);margin:0 0 24px;max-width:660px}
.actions{display:flex;gap:12px;flex-wrap:wrap}
.hero-card{background:var(--card);border:1px solid var(--border);border-radius:20px;padding:20px 24px;box-shadow:var(--shadow)}
.hero-card h3{margin:0 0 10px;font-size:15px;color:var(--muted);font-weight:700;text-transform:uppercase;letter-spacing:.04em}
.stat-row{display:flex;align-items:baseline;gap:12px;padding:9px 0;border-bottom:1px dashed var(--border)}
.stat-row:last-child{border-bottom:none}
.stat-row b{font-size:20px;min-width:92px;color:var(--accent)}
.stat-row span{color:var(--muted);font-size:15px}
.section-sub{color:var(--muted);margin:0 0 18px;max-width:720px}
.grid{display:grid;gap:14px}
.grid-3{grid-template-columns:repeat(3,1fr)}
.grid-4{grid-template-columns:repeat(4,1fr)}
.card{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:18px 18px 16px;color:var(--text);box-shadow:0 2px 10px rgba(28,33,84,.03);transition:transform .15s,box-shadow .15s,border-color .15s}
.card:hover{text-decoration:none;transform:translateY(-2px);box-shadow:var(--shadow);border-color:#cfd3f5}
.card h3{margin:8px 0 2px;font-size:18px}
.card p{margin:6px 0 12px;color:var(--muted);font-size:15px;flex:1}
.card-ru{color:var(--muted);font-size:13.5px;margin-bottom:2px}
.card .more{color:var(--accent);font-weight:700;font-size:14px}
.tag{display:inline-block;align-self:flex-start;font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:2px 9px;border-radius:999px}
.tag-present{background:#e7f7f0;color:#0b7a54}
.tag-past{background:#fff1e2;color:#a2540c}
.tag-future{background:#e9edff;color:#3944c9}
.card-cat h3{margin-top:0;font-size:17px}
.card-cat p{margin-bottom:10px}
.step-num{width:34px;height:34px;border-radius:10px;background:#eef0ff;color:var(--accent);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:16px}
.banner{display:flex;align-items:center;justify-content:space-between;gap:20px;background:linear-gradient(135deg,#4f46e5,#129c6e);color:#fff;border-radius:20px;padding:24px 28px;margin:34px 0 10px;flex-wrap:wrap}
.banner h2{margin:0 0 6px;font-size:24px;color:#fff}
.banner p{margin:0;opacity:.92;max-width:640px}
.cta{display:flex;align-items:center;justify-content:space-between;gap:20px;background:linear-gradient(135deg,#4f46e5,#6d5ef2);color:#fff;border-radius:20px;padding:24px 28px;margin:34px 0 8px;flex-wrap:wrap}
.cta h2{margin:0 0 6px;font-size:23px;color:#fff}
.cta p{margin:0;opacity:.93;max-width:650px;font-size:16px}
.cta .btn{white-space:nowrap}
.crumbs{font-size:14px;color:var(--muted);margin:4px 0 16px}
.crumbs a{color:var(--muted)}
.crumbs span{color:var(--text)}
article h2{margin-top:30px}
.formula{background:#fff;border:1px solid var(--border);border-left:4px solid var(--accent);border-radius:12px;padding:14px 18px;font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;font-size:16px;overflow-x:auto}
.table-wrap{overflow-x:auto;background:var(--card);border:1px solid var(--border);border-radius:14px}
table{border-collapse:collapse;width:100%;font-size:16px}
th,td{padding:10px 14px;text-align:left;border-bottom:1px solid var(--border);vertical-align:top}
thead th{background:#f4f5fb;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);white-space:nowrap}
tbody tr:last-child td,tbody tr:last-child th{border-bottom:none}
.t-table th{width:120px;white-space:nowrap;color:var(--muted);font-weight:700;background:#fafbff}
.words-table td:first-child{color:var(--muted);width:48px;font-variant-numeric:tabular-nums}
.words-table td:nth-child(2){font-weight:700}
.irr-table td:first-child{color:var(--muted);width:48px;font-variant-numeric:tabular-nums}
.irr-table td:nth-child(2),.irr-table td:nth-child(3),.irr-table td:nth-child(4){font-weight:700}
.forms{display:block;font-weight:500;color:var(--muted);font-size:13.5px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 4px}
.chip{display:inline-block;background:#fff;border:1px solid var(--border);border-radius:999px;padding:5px 13px;font-size:14px;color:var(--text)}
.chip:hover{border-color:var(--accent);color:var(--accent);text-decoration:none}
.signal{display:inline-block;background:#eef0ff;color:#3944c9;border-radius:8px;padding:4px 10px;font-size:14.5px;font-weight:600}
.examples{list-style:none;padding:0;margin:12px 0;display:grid;gap:8px}
.examples li{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:10px 14px;display:flex;flex-wrap:wrap;gap:4px 14px;justify-content:space-between}
.examples .en{font-weight:600}
.examples .ru{color:var(--muted)}
.tip{background:#fff8e8;border:1px solid #f4dfae;border-radius:12px;padding:12px 16px;margin:16px 0}
.tip b{color:#8a5a06}
.quiz{padding-left:22px;margin:10px 0 0;display:grid;gap:12px}
.quiz li{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:14px 16px}
.quiz .q{font-weight:700;margin-bottom:8px}
.quiz .opts{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
.quiz .opt{background:#f4f5fb;border-radius:8px;padding:3px 11px;font-size:15px}
.quiz details{border-top:1px dashed var(--border);padding-top:8px;color:var(--muted);font-size:15px}
.quiz summary{cursor:pointer;color:var(--accent);font-weight:600}
.quiz details p{margin:8px 0 0}
.site-footer{border-top:1px solid var(--border);background:#fff;padding:26px 0 34px;color:var(--muted);font-size:14.5px}
.footer-in{display:flex;justify-content:space-between;gap:14px 24px;flex-wrap:wrap}
.footer-links{display:flex;gap:16px;flex-wrap:wrap}
.footer-links a{color:var(--muted)}
.note{font-size:14px;color:var(--muted)}
@media (max-width:860px){
  .hero{grid-template-columns:1fr;gap:18px}
  .grid-3,.grid-4{grid-template-columns:repeat(2,1fr)}
}
@media (max-width:560px){
  body{font-size:16px}
  .grid-3,.grid-4{grid-template-columns:1fr}
  .nav{gap:12px}
  .header-in{gap:8px 14px}
  .banner,.cta{padding:20px}
  .btn{padding:11px 18px}
  .examples li{flex-direction:column;gap:2px}
}
"""

FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
    "%3Crect width='64' height='64' rx='14' fill='%234f46e5'/%3E"
    "%3Ctext x='32' y='45' font-size='36' font-family='Arial' font-weight='700' "
    "text-anchor='middle' fill='white'%3EA%3C/text%3E%3C/svg%3E"
)


# ============================== каркас страницы ==============================
def layout(cfg: Cfg, *, rel: str, title: str, description: str, body: str,
           root: str = "", active: str = "") -> str:
    """root — префикс относительных путей ('' для корня, '../' для вложенных)."""
    canonical = ""
    if cfg.base_url:
        url = esc(cfg.abs_url(rel))
        canonical = (
            f'<link rel="canonical" href="{url}">\n'
            f'<meta property="og:url" content="{url}">\n'
        )

    def nav_item(href: str, label: str, key: str) -> str:
        cls = ' class="active"' if key == active else ""
        return f'<a href="{root}{href}"{cls}>{label}</a>'

    nav = "".join([
        nav_item("tenses.html", "Времена", "tenses"),
        nav_item("words.html", "Слова", "words"),
        nav_item("irregular-verbs.html", "Глаголы", "irregular"),
        nav_item("rules.html", "Правила", "rules"),
    ])
    t = esc(title)
    d = esc(description)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="ru">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{t}</title>\n"
        f'<meta name="description" content="{d}">\n'
        f"{canonical}"
        f'<meta property="og:title" content="{t}">\n'
        f'<meta property="og:description" content="{d}">\n'
        '<meta property="og:type" content="website">\n'
        '<meta property="og:locale" content="ru_RU">\n'
        f'<link rel="icon" href="{FAVICON}">\n'
        f'<link rel="stylesheet" href="{root}assets/style.css">\n'
        "</head>\n<body>\n"
        '<header class="site-header"><div class="wrap header-in">'
        f'<a class="logo" href="{root}index.html"><span class="logo-mark">A</span> English Trainer</a>'
        f'<nav class="nav">{nav}</nav>'
        f'<a class="btn btn-sm" href="{esc(cfg.bot_url)}" target="_blank" rel="noopener">Открыть бота</a>'
        "</div></header>\n"
        f"<main><div class=\"wrap\">\n{body}\n</div></main>\n"
        '<footer class="site-footer"><div class="wrap footer-in">'
        '<div class="footer-links">'
        f'<a href="{root}tenses.html">Времена</a><a href="{root}words.html">Слова</a>'
        f'<a href="{root}irregular-verbs.html">Неправильные глаголы</a><a href="{root}rules.html">Правила</a>'
        f'<a href="{esc(cfg.bot_url)}" target="_blank" rel="noopener">Telegram-бот</a>'
        "</div>"
        f"<div>© {cfg.year} English Trainer · тренажёр английского в Telegram</div>"
        "</div></footer>\n"
        "</body>\n</html>\n"
    )


def cta(cfg: Cfg, title: str, text: str, topic: str | None = None) -> str:
    return (
        '<section class="cta"><div>'
        f"<h2>{esc(title)}</h2><p>{esc(text)}</p></div>"
        f'<a class="btn btn-light" href="{esc(cfg.deep(topic))}" target="_blank" rel="noopener">Открыть в Telegram →</a>'
        "</section>"
    )


def crumbs(root: str, items: list[tuple[str, str | None]]) -> str:
    parts = []
    for i, (label, href) in enumerate(items):
        if href:
            parts.append(f'<a href="{root}{href}">{esc(label)}</a>')
        else:
            parts.append(f"<span>{esc(label)}</span>")
    return '<nav class="crumbs" aria-label="Хлебные крошки">' + " / ".join(parts) + "</nav>"


def chips(links: list[tuple[str, str]]) -> str:
    return '<div class="chips">' + "".join(
        f'<a class="chip" href="{esc(href)}">{esc(label)}</a>' for href, label in links
    ) + "</div>"


GROUP_LABEL = {"present": "Present", "past": "Past", "future": "Future"}


# ============================== главная ==============================
def build_index(c: Content, cfg: Cfg) -> str:
    tense_cards = "".join(
        f'<a class="card" href="tenses/{t["key"]}.html">'
        f'<span class="tag tag-{t["group"]}">{GROUP_LABEL[t["group"]]}</span>'
        f'<h3>{esc(t["name"])}</h3><div class="card-ru">{esc(t["ru"])}</div>'
        f'<p>{esc(t["short"])}</p><span class="more">Урок и тренажёр →</span></a>'
        for t in c.tenses
    )
    word_cards = "".join(
        f'<a class="card card-cat" href="words/{c.cat_slug[cat]}.html">'
        f'<h3>{esc(cat)}</h3><p>{sum(1 for w in c.words if w["cat"] == cat)} слов с переводом</p>'
        f'<span class="more">Открыть список →</span></a>'
        for cat in c.cats
    )
    rule_cards = "".join(
        f'<a class="card" href="rules/{r["key"]}.html">'
        f'<h3>{esc(r["title"])}</h3><div class="card-ru">{esc(r["ru"])}</div>'
        f'<p>{esc(r["short"])}</p><span class="more">Читать правило →</span></a>'
        for r in c.rules
    )
    body = f"""
<section class="hero">
  <div>
    <span class="badge">● Бесплатно в Telegram</span>
    <h1>Тренажёр английского языка в Telegram</h1>
    <p class="lead">12 времён, 1000 слов и 108 неправильных глаголов. Короткие вопросы с объяснениями — занимайтесь по 5 минут в день там, где вам удобно.</p>
    <div class="actions">
      <a class="btn" href="{esc(cfg.bot_url)}" target="_blank" rel="noopener">Открыть бота →</a>
      <a class="btn btn-ghost" href="#tenses">Времена</a>
      <a class="btn btn-ghost" href="#words">Слова</a>
    </div>
  </div>
  <div class="hero-card">
    <h3>Что внутри</h3>
    <div class="stat-row"><b>12</b><span>времён английского с примерами</span></div>
    <div class="stat-row"><b>48</b><span>упражнений с объяснениями</span></div>
    <div class="stat-row"><b>1000</b><span>слов в 20 темах</span></div>
    <div class="stat-row"><b>108</b><span>неправильных глаголов</span></div>
    <div class="stat-row"><b>0 ₽</b><span>чтобы начать тренироваться</span></div>
  </div>
</section>

<h2>Как это работает</h2>
<section class="grid grid-3">
  <div class="card"><span class="step-num">1</span><h3>Выберите тему</h3><p>Время, набор слов или неправильные глаголы — в боте 34 темы.</p></div>
  <div class="card"><span class="step-num">2</span><h3>Отвечайте на вопросы</h3><p>10 коротких вопросов с вариантами ответа. На каждый — объяснение.</p></div>
  <div class="card"><span class="step-num">3</span><h3>Следите за прогрессом</h3><p>Бот считает серию дней и точность, а слабые темы можно повторять.</p></div>
</section>

<h2 id="tenses">Времена английского языка</h2>
<p class="section-sub">Все 12 времён: когда используются, формула, таблица, примеры с переводом и упражнения для закрепления.</p>
<section class="grid grid-3">{tense_cards}</section>

<h2 id="words">Английские слова по темам</h2>
<p class="section-sub">1000 самых нужных слов, разбитых на 20 тем по 50 слов. Списки с переводом открыты бесплатно.</p>
<section class="grid grid-4">{word_cards}</section>

<div class="banner">
  <div>
    <h2>Неправильные глаголы — в одной таблице</h2>
    <p>108 глаголов: V1, V2, V3 и перевод. Тренируйте формы прямо в боте.</p>
  </div>
  <a class="btn btn-light" href="irregular-verbs.html">Открыть таблицу →</a>
</div>

<h2>Правила английского простыми словами</h2>
<p class="section-sub">10 тем, которые закрывают большинство вопросов новичков: артикли, to be, do/does, словообразование и другие.</p>
<section class="grid grid-3">{rule_cards}</section>
{cta(cfg, "Начните тренироваться бесплатно", "Неправильные глаголы, тема «Люди и семья» и Present Simple — 20 вопросов в день бесплатно. Pro открывает все темы без лимита.")}
"""
    return layout(
        cfg, rel="index.html", title="Тренажёр английского языка в Telegram — времена, слова и неправильные глаголы",
        description="Бесплатный тренажёр английского в Telegram: 12 времён с объяснениями, 1000 слов по темам, 108 неправильных глаголов. Короткие вопросы, прогресс и серия дней.",
        body=body,
    )


# ============================== времена ==============================
def build_tenses_hub(c: Content, cfg: Cfg) -> str:
    sections = []
    for group in ("present", "past", "future"):
        cards = "".join(
            f'<a class="card" href="tenses/{t["key"]}.html">'
            f'<span class="tag tag-{t["group"]}">{GROUP_LABEL[t["group"]]}</span>'
            f'<h3>{esc(t["name"])}</h3><div class="card-ru">{esc(t["ru"])}</div>'
            f'<p>{esc(t["short"])}</p><span class="more">Правило и упражнения →</span></a>'
            for t in c.tenses if t["group"] == group
        )
        sections.append(f'<h2 id="{group}">{group.capitalize()} — {"настоящее" if group == "present" else "прошлое" if group == "past" else "будущее"} время</h2>'
                        f'<section class="grid grid-3">{cards}</section>')
    body = f"""
{crumbs("", [("Главная", "index.html"), ("Времена", None)])}
<h1>Времена английского языка: 12 времён с примерами и упражнениями</h1>
<p class="lead">В английском 12 времён, но пугаться не стоит: каждое из них — это простая формула и понятная ситуация. Выберите время, изучите правило и закрепите его на коротких упражнениях.</p>
{''.join(sections)}
{cta(cfg, "Потренируйте времена в боте", "4 вопроса с объяснениями на каждое время. Present Simple доступен бесплатно, остальные — в Pro.")}
"""
    return layout(
        cfg, rel="tenses.html", active="tenses",
        title="Времена английского языка: 12 времён, правила, примеры и упражнения",
        description="Все 12 времён английского языка: Present, Past и Future. Формулы, таблицы, примеры с переводом, слова-маркеры и упражнения с объяснениями.",
        body=body,
    )


def build_tense_page(c: Content, cfg: Cfg, t: dict) -> str:
    k = t["key"]
    rows = "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in t.get("table", []))
    signals = "".join(f'<span class="signal">{esc(s)}</span>' for s in t.get("signals", []))
    examples = "".join(
        f'<li><span class="en">{esc(en)}</span><span class="ru">{esc(ru)}</span></li>'
        for en, ru in t.get("examples", [])
    )
    quiz_items = []
    for i, q in enumerate(t.get("quiz", []), 1):
        opts = "".join(f'<span class="opt">{esc(o)}</span>' for o in q["opts"])
        correct = q["opts"][int(q["a"])]
        why = f" — {esc(q['why'])}" if q.get("why") else ""
        quiz_items.append(
            f'<li><div class="q">{i}. {esc(q["q"])}</div><div class="opts">{opts}</div>'
            f'<details><summary>Показать ответ</summary><p><b>Ответ: {esc(correct)}</b>{why}</p></details></li>'
        )
    other_chips = chips([
        (f'{k2}.html', t2["name"]) for t2 in c.tenses if (k2 := t2["key"]) != k
    ])
    body = f"""
{crumbs("", [("Главная", "../index.html"), ("Времена", "../tenses.html"), (t["name"], None)])}
<article>
<h1>{esc(t["name"])}<span class="h1-sub">{esc(t["ru"])}</span></h1>
<p class="lead">{esc(t["short"])}</p>
<h2>Когда используется</h2>
<p>{esc(t["when"])}</p>
<h2>Формула</h2>
<div class="formula">{esc(t["formula"])}</div>
<h2>Таблица</h2>
<div class="table-wrap"><table class="t-table"><tbody>{rows}</tbody></table></div>
<h2>Слова-маркеры</h2>
<div class="chips">{signals}</div>
<h2>Примеры</h2>
<ul class="examples">{examples}</ul>
<div class="tip"><b>Совет:</b> {esc(t["tip"])}</div>
<h2>Упражнения</h2>
<p>Проверьте себя: выберите правильный вариант, а затем откройте ответ с объяснением.</p>
<ol class="quiz">{''.join(quiz_items)}</ol>
{cta(cfg, f"Тренажёр {t['name']} в Telegram", "Те же вопросы с объяснениями в удобном формате — с телефона и с сохранением прогресса.", "t_" + k)}
<h2>Другие времена</h2>
{other_chips}
</article>
"""
    return layout(
        cfg, rel=f"tenses/{k}.html", active="tenses", root="../",
        title=f'{t["name"]} ({t["ru"].lower()}): правило, примеры и упражнения',
        description=f'{t["name"]} в английском: {t["short"][0].lower() + t["short"][1:]} Когда используется, формула {one_line(t["formula"])}, таблица, примеры с переводом и упражнения с объяснениями.',
        body=body,
    )


# ============================== слова ==============================
def build_words_hub(c: Content, cfg: Cfg) -> str:
    cards = "".join(
        f'<a class="card card-cat" href="words/{c.cat_slug[cat]}.html">'
        f'<h3>{esc(cat)}</h3><p>{sum(1 for w in c.words if w["cat"] == cat)} слов с переводом и тренажёром</p>'
        f'<span class="more">Открыть список →</span></a>'
        for cat in c.cats
    )
    body = f"""
{crumbs("", [("Главная", "index.html"), ("Слова", None)])}
<h1>Английские слова по темам: 1000 слов с переводом</h1>
<p class="lead">20 тем по 50 самых нужных слов: семья, еда, дом, транспорт, работа, учёба и другие. Выбирайте тему, учите список и закрепляйте слова в тренажёре.</p>
<section class="grid grid-4">{cards}</section>
{cta(cfg, "Учите слова в игровой форме", "В боте каждое слово проверяется в 4 вариантах ответа, а объяснение помогает запомнить перевод.")}
"""
    return layout(
        cfg, rel="words.html", active="words",
        title="Английские слова по темам: 1000 слов с переводом и тренажёром",
        description="1000 английских слов с переводом, разбитых на 20 тем: люди и семья, еда, дом, город и транспорт, работа, учёба, спорт и другие. Списки слов и тренажёр в Telegram.",
        body=body,
    )


def build_word_page(c: Content, cfg: Cfg, cat: str) -> str:
    slug = c.cat_slug[cat]
    pool = [w for w in c.words if w["cat"] == cat]
    rows = []
    for i, w in enumerate(pool, 1):
        forms = ""
        if w.get("v2"):
            forms = f'<span class="forms">{esc(w["v2"])} · {esc(w["v3"])}</span>'
        rows.append(f'<tr><td>{i}</td><td>{esc(w["word"])}{forms}</td><td>{esc(w["ru"])}</td></tr>')
    other = chips([(f'{c.cat_slug[x]}.html', x) for x in c.cats if x != cat])
    n = len(pool)
    body = f"""
{crumbs("", [("Главная", "../index.html"), ("Слова", "../words.html"), (cat, None)])}
<article>
<h1>Английские слова на тему «{esc(cat)}»: {n} слов с переводом</h1>
<p class="lead">Список из {n} английских слов по теме «{esc(cat)}» с переводом. Учите слова небольшими порциями и сразу проверяйте себя в тренажёре.</p>
{cta(cfg, f"Выучить тему «{cat}»", f"Тренажёр по теме «{cat}»: вопросы с вариантами ответа и объяснениями." if cat == "Люди и семья" else f"Тренажёр по теме «{cat}» доступен в Pro вместе с остальными 19 темами.", "w_" + slug)}
<div class="table-wrap"><table class="words-table">
<thead><tr><th>№</th><th>Английский</th><th>Перевод</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table></div>
<p class="note">У неправильных глаголов под словом указаны формы Past Simple и Past Participle.</p>
{cta(cfg, "Проверьте, как запомнились слова", "Короткий раунд в Telegram-боте покажет, какие слова уже отскакивают от зубов, а какие стоит повторить.")}
<h2>Другие темы слов</h2>
{other}
</article>
"""
    return layout(
        cfg, rel=f"words/{slug}.html", active="words", root="../",
        title=f"Английские слова на тему «{cat}»: {n} слов с переводом",
        description=f"{n} английских слов по теме «{cat}» с переводом на русский. Список для изучения и тренажёр в Telegram, чтобы запомнить слова.",
        body=body,
    )


# ============================== неправильные глаголы ==============================
def build_irregular(c: Content, cfg: Cfg) -> str:
    rows = "".join(
        f'<tr><td>{i}</td><td>{esc(v["v1"])}</td><td>{esc(v["v2"])}</td><td>{esc(v["v3"])}</td><td>{esc(v["ru"])}</td></tr>'
        for i, v in enumerate(c.irregular, 1)
    )
    related = chips([
        ("tenses/past-simple.html", "Past Simple"),
        ("tenses/present-perfect.html", "Present Perfect"),
        ("tenses/past-perfect.html", "Past Perfect"),
        ("words/glagoly.html", "Слова: Глаголы"),
    ])
    body = f"""
{crumbs("", [("Главная", "index.html"), ("Неправильные глаголы", None)])}
<article>
<h1>Неправильные глаголы английского языка: таблица из {len(c.irregular)} глаголов с переводом</h1>
<p class="lead">V1 — начальная форма, V2 — Past Simple, V3 — Past Participle. Выучите три формы — и времена Past Simple, Present Perfect и Passive перестанут быть загадкой.</p>
{cta(cfg, "Тренировка неправильных глаголов", "Бот спрашивает формы глаголов и сразу объясняет правильный ответ. Неправильные глаголы доступны бесплатно.")}
<div class="table-wrap"><table class="irr-table">
<thead><tr><th>№</th><th>V1</th><th>V2 · Past Simple</th><th>V3 · Past Participle</th><th>Перевод</th></tr></thead>
<tbody>{rows}</tbody>
</table></div>
{cta(cfg, "Выучите все 108 глаголов", "Короткие раунды по 10 вопросов в Telegram — с объяснением после каждого ответа.")}
<h2>Смотрите также</h2>
{related}
</article>
"""
    return layout(
        cfg, rel="irregular-verbs.html", active="irregular",
        title=f"Неправильные глаголы английского языка: таблица из {len(c.irregular)} глаголов с переводом",
        description=f"Полная таблица неправильных глаголов английского языка: V1, V2 (Past Simple), V3 (Past Participle) и перевод. {len(c.irregular)} самых нужных глаголов и тренажёр в Telegram.",
        body=body,
    )


# ============================== правила ==============================
def build_rules_hub(c: Content, cfg: Cfg) -> str:
    cards = "".join(
        f'<a class="card" href="rules/{r["key"]}.html">'
        f'<h3>{esc(r["title"])}</h3><div class="card-ru">{esc(r["ru"])}</div>'
        f'<p>{esc(r["short"])}</p><span class="more">Читать правило →</span></a>'
        for r in c.rules
    )
    body = f"""
{crumbs("", [("Главная", "index.html"), ("Правила", None)])}
<h1>Правила английского языка: 10 тем простыми словами</h1>
<p class="lead">Артикли, глагол to be, do/does, неправильные глаголы, порядок слов и другие темы, без которых не обходится ни одно предложение. Короткая теория, таблицы и примеры с переводом.</p>
<section class="grid grid-3">{cards}</section>
{cta(cfg, "Закрепите правила на практике", "Короткие вопросы в Telegram-боте с объяснением после каждого ответа.")}
"""
    return layout(
        cfg, rel="rules.html", active="rules",
        title="Правила английского языка: 10 важных тем простыми словами",
        description="Основные правила английского языка для начинающих: артикли, to be, do/does, неправильные глаголы, ing-форма, порядок слов, модальные глаголы. Таблицы и примеры с переводом.",
        body=body,
    )


def build_rule_page(c: Content, cfg: Cfg, r: dict) -> str:
    k = r["key"]
    rows = "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in r.get("table", []))
    signals = "".join(f'<span class="signal">{esc(s)}</span>' for s in r.get("signals", []))
    examples = "".join(
        f'<li><span class="en">{esc(en)}</span><span class="ru">{esc(ru)}</span></li>'
        for en, ru in r.get("examples", [])
    )
    table_html = (
        f'<h2>Таблица</h2><div class="table-wrap"><table class="t-table"><tbody>{rows}</tbody></table></div>'
        if rows else ""
    )
    signals_html = (
        f'<h2>Слова-подсказки</h2><div class="chips">{signals}</div>' if signals else ""
    )
    tip_html = f'<div class="tip"><b>Совет:</b> {esc(r["tip"])}</div>' if r.get("tip") else ""
    other = chips([(f'{x["key"]}.html', x["title"]) for x in c.rules if x["key"] != k])
    body = f"""
{crumbs("", [("Главная", "../index.html"), ("Правила", "../rules.html"), (r["title"], None)])}
<article>
<h1>{esc(r["title"])}<span class="h1-sub">{esc(r["ru"])}</span></h1>
<p class="lead">{esc(r["short"])}</p>
<h2>Суть правила</h2>
<p>{esc(r["when"])}</p>
<h2>Формула</h2>
<div class="formula">{esc(r["formula"])}</div>
{table_html}
{signals_html}
<h2>Примеры</h2>
<ul class="examples">{examples}</ul>
{tip_html}
{cta(cfg, "Потренируйтесь в Telegram", f"Правило «{r['title']}» встретится в вопросах на времена и слова. Начните с бесплатных тем.")}
<h2>Другие правила</h2>
{other}
</article>
"""
    return layout(
        cfg, rel=f"rules/{k}.html", active="rules", root="../",
        title=f'{r["title"]} в английском: правило и примеры',
        description=f'{r["title"]} ({r["ru"]}): {r["short"]} Простое объяснение, таблица, примеры с переводом и советы.',
        body=body,
    )


# ============================== сборка ==============================
def build_site(content_dir: str | Path | None = None, *, bot: str, base_url: str = "",
               out: str | Path = "docs") -> dict:
    c = Content(content_dir or (ROOT / "data"))
    out_dir = Path(out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "assets").mkdir(parents=True)
    (out_dir / "tenses").mkdir()
    (out_dir / "words").mkdir()
    (out_dir / "rules").mkdir()
    (out_dir / "assets" / "style.css").write_text(CSS.strip() + "\n", encoding="utf-8")

    cfg = Cfg(bot=bot.lstrip("@"), base_url=base_url.rstrip("/"), out=out_dir, year=date.today().year)
    pages: list[tuple[str, float]] = []

    def save(rel: str, html_text: str, priority: float) -> None:
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html_text, encoding="utf-8")
        pages.append((rel, priority))

    save("index.html", build_index(c, cfg), 1.0)
    save("tenses.html", build_tenses_hub(c, cfg), 0.9)
    save("words.html", build_words_hub(c, cfg), 0.9)
    save("irregular-verbs.html", build_irregular(c, cfg), 0.9)
    save("rules.html", build_rules_hub(c, cfg), 0.8)
    for t in c.tenses:
        save(f'tenses/{t["key"]}.html', build_tense_page(c, cfg, t), 0.8)
    for cat in c.cats:
        save(f'words/{c.cat_slug[cat]}.html', build_word_page(c, cfg, cat), 0.7)
    for r in c.rules:
        save(f'rules/{r["key"]}.html', build_rule_page(c, cfg, r), 0.6)

    # robots.txt и sitemap.xml (sitemap — только если известен адрес сайта)
    robots = "User-agent: *\nAllow: /\n"
    if cfg.base_url:
        robots += f"Sitemap: {cfg.base_url}/sitemap.xml\n"
    (out_dir / "robots.txt").write_text(robots, encoding="utf-8")

    if cfg.base_url:
        today = date.today().isoformat()
        urls = "".join(
            f"  <url><loc>{esc(cfg.abs_url(rel))}</loc><lastmod>{today}</lastmod><priority>{p}</priority></url>\n"
            for rel, p in pages
        )
        sitemap = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{urls}</urlset>\n"
        )
        (out_dir / "sitemap.xml").write_text(sitemap, encoding="utf-8")

    return {"pages": len(pages), "out": str(out_dir), "bot": cfg.bot, "base_url": cfg.base_url}


def main() -> None:
    ap = argparse.ArgumentParser(description="Сборка SEO-сайта для бота-тренажёра")
    ap.add_argument("--bot", default=os.environ.get("BOT_USERNAME", "your_bot"),
                    help="username бота в Telegram (без @), например my_english_bot")
    ap.add_argument("--base-url", default=os.environ.get("SITE_URL", ""),
                    help="будущий адрес сайта, например https://user.github.io/english-bot")
    ap.add_argument("--out", default="docs", help="папка для готового сайта (по умолчанию docs)")
    args = ap.parse_args()

    res = build_site(bot=args.bot, base_url=args.base_url, out=args.out)
    print(f"Готово: {res['pages']} страниц → {res['out']}")
    if res["bot"] == "your_bot":
        print("⚠  Указан placeholder-бот your_bot. Пересобери с --bot <username_бота>, чтобы кнопки вели в бота.")
    if not res["base_url"]:
        print("⚠  Не указан --base-url: canonical и sitemap.xml не созданы (нужны для продакшена).")
    else:
        print(f"   Сайт: {res['base_url']}/  ·  sitemap.xml создан")


if __name__ == "__main__":
    main()
