/* Общие helpers для всех страниц Serjant Lab */

const SESSION_KEY = 'el_session';
const PROGRESS_KEY = 'el_progress';
const THEME_KEY = 'el_theme';

/* Telegram-бот Serjant Lab: @chaneltelebot */
const BOT_USERNAME = 'chaneltelebot';
const BOT_URL = 'https://t.me/' + BOT_USERNAME;
const BOT_REF_URL = BOT_URL + '?start=ref';

function currentTheme(){ return localStorage.getItem(THEME_KEY) || 'light'; }
function applyTheme(theme){
  document.documentElement.dataset.theme = theme;
  localStorage.setItem(THEME_KEY, theme);
}
document.documentElement.dataset.theme = currentTheme();

function getSession(){
  try { return JSON.parse(localStorage.getItem(SESSION_KEY) || 'null'); }
  catch(e){ return null; }
}
function saveSession(user){ localStorage.setItem(SESSION_KEY, JSON.stringify(user)); }
function clearSession(){ localStorage.removeItem(SESSION_KEY); }

function progressKey(){ const s = getSession(); return PROGRESS_KEY + '_' + (s ? s.login : 'guest'); }
function getProgress(){
  try { return JSON.parse(localStorage.getItem(progressKey()) || '{}'); }
  catch(e){ return {}; }
}
function saveProgress(p){ localStorage.setItem(progressKey(), JSON.stringify(p)); }

/* --- валюта профиля: звёзды --- */
function getStars(){ return getProgress().stars || 0; }
function addStars(n){
  const p = getProgress();
  p.stars = (p.stars || 0) + n;
  saveProgress(p);
  updateStarChips(p.stars);
  return p.stars;
}
function updateStarChips(value){
  document.querySelectorAll('[data-star-balance]').forEach(el => el.textContent = value);
}
function spendStars(n){
  const p = getProgress();
  if ((p.stars || 0) < n) return false;
  p.stars -= n;
  saveProgress(p);
  updateStarChips(p.stars);
  return true;
}
const DEFAULT_AVATAR = {
  skin:'#f1c27d', hair:'#2b1d0e', hairStyle:'short', outfit:'#4f6ef7',
  bg:'#eef2ff', hat:'none', glasses:'none'
};
function getAvatar(){ return Object.assign({}, DEFAULT_AVATAR, getProgress().avatar || {}); }
function getOwnedItems(){ return getProgress().owned || []; }
function saveAvatar(avatar, owned){
  const p = getProgress();
  p.avatar = avatar;
  p.owned = owned;
  saveProgress(p);
}
function markLessonDone(key, score, total){
  const p = getProgress();
  const old = p[key];
  p[key] = { done:true, score:Math.max(score, old ? old.score : 0), total:total };
  saveProgress(p);
}
function saveTaskResult(key, score, total){
  const p = getProgress();
  const k = 'task:' + key;
  const old = p[k];
  if (!old || score > old.score) p[k] = { done:true, score:score, total:total };
  saveProgress(p);
}

/* --- серия дней (streak) --- */
function dateStr(d){
  return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0');
}
function getStreak(){
  const s = getProgress().streak;
  return s || {current:0, best:0, last:''};
}
function touchStreak(){
  const p = getProgress();
  const today = dateStr(new Date());
  const y = new Date(); y.setDate(y.getDate() - 1);
  const s = p.streak || {current:0, best:0, last:''};
  if (s.last !== today){
    s.current = s.last === dateStr(y) ? (s.current || 0) + 1 : 1;
    s.last = today;
    s.best = Math.max(s.best || 0, s.current);
  }
  p.streak = s;
  saveProgress(p);
  return s;
}

/* --- рекомендации после теста --- */
const RULE_TITLES = {
  'irregular-verbs':'Неправильные глаголы', 'articles':'Артикли a / an / the',
  'to-be':'Глагол to be', 'do-does':'Do / does / did',
  'third-person-s':'Окончание -s', 'ing-form':'Форма V-ing',
  'signal-words':'Сигналные слова', 'perfect-vs-past':'Perfect или Past?',
  'word-order':'Порядок слов в вопросе', 'modals':'Модальные глаголы'
};
const TENSE_NAMES = {
  'present-simple':'Present Simple', 'present-continuous':'Present Continuous',
  'present-perfect':'Present Perfect', 'present-perfect-continuous':'Present Perfect Continuous',
  'past-simple':'Past Simple', 'past-continuous':'Past Continuous',
  'past-perfect':'Past Perfect', 'past-perfect-continuous':'Past Perfect Continuous',
  'future-simple':'Future Simple', 'future-continuous':'Future Continuous',
  'future-perfect':'Future Perfect', 'future-perfect-continuous':'Future Perfect Continuous'
};
const TENSE_RULES = {
  'present-simple':['third-person-s','do-does','signal-words'],
  'present-continuous':['to-be','ing-form','signal-words'],
  'present-perfect':['perfect-vs-past','irregular-verbs'],
  'present-perfect-continuous':['signal-words','irregular-verbs'],
  'past-simple':['irregular-verbs','signal-words'],
  'past-continuous':['to-be','signal-words'],
  'past-perfect':['irregular-verbs','perfect-vs-past'],
  'past-perfect-continuous':['irregular-verbs','signal-words'],
  'future-simple':['modals','signal-words'],
  'future-continuous':['to-be','ing-form'],
  'future-perfect':['irregular-verbs','perfect-vs-past'],
  'future-perfect-continuous':['irregular-verbs','ing-form']
};
function buildRecommendations(sources){
  const counts = {};
  (sources || []).forEach(s => { if (s) counts[s] = (counts[s] || 0) + 1; });
  const ordered = Object.keys(counts).sort((a,b) => counts[b] - counts[a]);
  const out = [], seen = new Set();
  function add(title, href, sub){
    if (seen.has(href)) return;
    seen.add(href);
    out.push({title:title, href:href, sub:sub});
  }
  ordered.forEach(src => {
    if (src === 'word'){
      add('Словарь 1000 слов', 'words.html', 'Повторите лексику');
    } else if (src.indexOf('rule:') === 0){
      const k = src.slice(5);
      add(RULE_TITLES[k] || 'Правило', 'rule.html?r=' + k, 'Повторить правило');
    } else if (src.indexOf('tense:') === 0){
      const k = src.slice(6);
      add('Урок: ' + (TENSE_NAMES[k] || k), 'lesson.html?t=' + k, 'Вернуться к уроку');
      (TENSE_RULES[k] || []).slice(0,2).forEach(rk =>
        add(RULE_TITLES[rk] || rk, 'rule.html?r=' + rk, 'Связанное правило'));
    }
  });
  if (!out.length) add('Все правила', 'rules.html', 'Выберите тему для повторения');
  return out.slice(0,4);
}
function recommendationsHTML(sources){
  const recs = buildRecommendations(sources);
  if (!recs.length) return '';
  return '<div class="recs"><h3>💡 Рекомендуем повторить</h3><div class="recs-grid">' +
    recs.map(r => '<a href="' + r.href + '" class="rec"><b>' + esc(r.title) + '</b><span>' + esc(r.sub) + '</span></a>').join('') +
    '</div></div>';
}

async function apiGet(path){
  const res = await fetch(path, {cache:'no-store'});
  if (!res.ok) throw new Error('Не удалось загрузить ' + path + ' (HTTP ' + res.status + ')');
  return res.json();
}

function headerHTML(active){
  const s = getSession();
  const links = [
    ['index.html','Главная'],
    ['courses.html','Времена'],
    ['rules.html','Правила'],
    ['tasks.html','Задания'],
    ['words.html','1000 слов'],
    ['profile.html','Профиль']
  ];
  const nav = links.map(([href,label]) =>
    '<a href="' + href + '"' + (active === href ? ' class="active"' : '') + '>' + label + '</a>'
  ).join('');
  const st = getStreak();
  const streakChip = st.current > 0 ? '<span class="streak-chip" title="Рекорд: ' + (st.best || st.current) + ' дней">🔥 ' + st.current + '</span>' : '';
  const starChip = '<span class="star-chip" title="Ваш баланс звёзд">⭐ <b data-star-balance>' + getStars() + '</b></span>';
  const user = s
    ? '<div class="user-area">' + starChip + streakChip + '<a href="profile.html" class="user-chip"><span class="avatar">' + (s.name || s.login).charAt(0).toUpperCase() + '</span>' + (s.name || s.login) + '</a><button class="logout" id="logoutBtn">Выйти</button></div>'
    : '<div class="user-area">' + starChip + streakChip + '<a href="profile.html" class="btn small">Профиль</a></div>';
  return '<header class="header"><div class="container">' +
    '<a href="index.html" class="logo"><span class="icon">SL</span>Serjant <span>Lab</span></a>' +
    '<nav class="nav" id="mainNav">' + nav + '</nav>' +
    '<div style="display:flex;align-items:center;gap:10px">' + user +
    '<div class="settings"><button class="settings-btn" id="settingsBtn" title="Настройки">⚙</button>' +
    '<div class="settings-menu" id="settingsMenu"><div class="settings-title">Тема оформления</div>' +
    '<button data-theme="light">☀ Светлая</button><button data-theme="dark">☾ Тёмная</button></div></div>' +
    '<button class="menu-btn" id="menuBtn" aria-label="Меню">☰</button></div>' +
    '</div></header>';
}
function mountHeader(active){
  document.body.insertAdjacentHTML('afterbegin', headerHTML(active));
  const btn = document.getElementById('menuBtn');
  const nav = document.getElementById('mainNav');
  if (btn && nav) btn.onclick = () => nav.classList.toggle('open');
  const out = document.getElementById('logoutBtn');
  if (out) out.onclick = () => { clearSession(); location.href = 'index.html'; };

  const settingsBtn = document.getElementById('settingsBtn');
  const settingsMenu = document.getElementById('settingsMenu');
  if (settingsBtn && settingsMenu){
    const sync = () => settingsMenu.querySelectorAll('[data-theme]').forEach(b =>
      b.classList.toggle('active', b.dataset.theme === currentTheme()));
    settingsBtn.onclick = e => { e.stopPropagation(); settingsMenu.classList.toggle('open'); };
    document.addEventListener('click', e => {
      if (!settingsMenu.contains(e.target) && e.target !== settingsBtn) settingsMenu.classList.remove('open');
    });
    settingsMenu.querySelectorAll('[data-theme]').forEach(b => b.onclick = () => {
      applyTheme(b.dataset.theme); sync(); settingsMenu.classList.remove('open');
    });
    sync();
  }
}
function footerHTML(){
  return '<footer class="footer container"><div>Serjant Lab — учим английский простыми словами · ' +
    '<a href="referral.html">🤝 Пригласить друзей</a></div>' +
    '<div><a href="../index.html#portfolio">← В портфолио</a> · SERJANT DEV</div></footer>';
}
function mountFooter(){ document.body.insertAdjacentHTML('beforeend', footerHTML()); }

function esc(str){
  return String(str).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
