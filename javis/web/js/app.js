// 앱 진입점: 인증, 레이아웃, 라우팅, 전역 상태
import { html, render, useState, useEffect, useCallback } from '../vendor/preact-htm.js';
import { get, post, subscribe, setUnauthorizedHandler, closeEvents } from './api.js';
import { AppContext, Icon, Toasts, DialogHost, Modal, toast, toastError, Banner } from './ui.js';
import { clockTime, dateOnly } from './format.js';
import { Dashboard } from './pages/dashboard.js';
import { MarketList, MarketDetail } from './pages/market.js';
import { StrategiesPage, StrategyDetail } from './pages/strategies.js';
import { StrategyBuilder } from './pages/builder.js';
import { BotsPage, BotDetail } from './pages/bots.js';
import { HistoryPage } from './pages/history.js';
import { SettingsPage } from './pages/settings.js';

const NAV = [
  ['/', 'home', '대시보드', '홈'],
  ['/market', 'market', '시장', '시장'],
  ['/strategies', 'strategy', '전략', '전략'],
  ['/bots', 'bot', '자동매매', '봇'],
  ['/history', 'history', '거래 내역', '내역'],
  ['/settings', 'settings', '설정', '설정'],
];

function parseRoute() {
  const hash = location.hash.replace(/^#/, '') || '/';
  const [path, query] = hash.split('?');
  const parts = path.split('/').filter(Boolean).map(decodeURIComponent);
  return { path, parts, query: new URLSearchParams(query || '') };
}

function resolve(route) {
  const [a, b, c] = route.parts;
  if (!a) return { title: '대시보드', nav: '/', view: html`<${Dashboard} />` };
  if (a === 'market') {
    if (b) return { title: '종목', nav: '/market', back: '#/market', view: html`<${MarketDetail} key=${b} symbol=${b} />` };
    return { title: '시장', nav: '/market', view: html`<${MarketList} />` };
  }
  if (a === 'strategies') {
    if (b === 's' && c) return { title: '전략 상세', nav: '/strategies', back: '#/strategies', view: html`<${StrategyDetail} key=${c} id=${c} />` };
    if (b === 'new') return { title: '전략 만들기', nav: '/strategies', back: '#/strategies', view: html`<${StrategyBuilder} key=${route.query.get('from') || 'new'} from=${route.query.get('from')} />` };
    return { title: '전략', nav: '/strategies', view: html`<${StrategiesPage} tab=${b || 'library'} query=${route.query} />` };
  }
  if (a === 'bots') {
    if (b) return { title: '봇 상세', nav: '/bots', back: '#/bots', view: html`<${BotDetail} key=${b} id=${b} />` };
    return { title: '자동매매', nav: '/bots', view: html`<${BotsPage} query=${route.query} />` };
  }
  if (a === 'history') return { title: '거래 내역', nav: '/history', view: html`<${HistoryPage} tab=${b || 'trades'} />` };
  if (a === 'settings') return { title: '설정', nav: '/settings', view: html`<${SettingsPage} />` };
  return { title: '찾을 수 없음', nav: '', view: html`<div class="empty">없는 화면입니다. <a href="#/" style="text-decoration:underline">대시보드로</a></div>` };
}

function Login({ onDone }) {
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try { await post('/login', { password }); onDone(); } catch (err) { setError(err.message); }
    setBusy(false);
  };
  return html`<div class="login-wrap"><form class="card login-card stack" onSubmit=${submit}>
    <div class="brand" style="padding:0"><img src="icon.svg" alt="" />Javis Stock</div>
    <div class="field"><label for="pw">비밀번호</label>
      <input id="pw" class="input" type="password" autocomplete="current-password" autofocus value=${password} onInput=${(e) => setPassword(e.target.value)} /></div>
    ${error ? html`<div class="small" style="color:var(--critical)">${error}</div>` : null}
    <button class="btn primary block" disabled=${busy || !password}>로그인</button>
  </form></div>`;
}

function Shell() {
  const [route, setRoute] = useState(parseRoute());
  const [meta, setMeta] = useState(null);
  const [summary, setSummary] = useState(null);
  const [offline, setOffline] = useState(false);
  const [theme, setThemeState] = useState(() => { try { return localStorage.getItem('javis-theme') || 'auto'; } catch (e) { return 'auto'; } });

  useEffect(() => {
    const onHash = () => { setRoute(parseRoute()); window.scrollTo(0, 0); };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    if (theme === 'auto') document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('javis-theme', theme); } catch (e) { /* 저장 불가 환경 */ }
  }, [theme]);
  const [osDark, setOsDark] = useState(() => window.matchMedia('(prefers-color-scheme: dark)').matches);
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const fn = (e) => setOsDark(e.matches);
    mq.addEventListener('change', fn);
    return () => mq.removeEventListener('change', fn);
  }, []);
  const effectiveTheme = theme === 'auto' ? (osDark ? 'dark' : 'light') : theme;

  const reloadSummary = useCallback(async () => {
    try { setSummary(await get('/summary')); setOffline(false); } catch (e) { if (e.status === 0) setOffline(true); }
  }, []);
  useEffect(() => {
    get('/meta').then(setMeta).catch(toastError);
    reloadSummary();
    const timer = setInterval(() => { if (!document.hidden) reloadSummary(); }, 2500);
    let pending = null;
    const unsub = subscribe((msg) => {
      if (msg.type === 'tick' || pending) return;
      pending = setTimeout(() => { pending = null; reloadSummary(); }, 300);
    });
    return () => { clearInterval(timer); unsub(); };
  }, []);

  const [killOpen, setKillOpen] = useState(false);
  const kill = async (liquidate) => {
    setKillOpen(false);
    try {
      await post('/kill', { liquidate });
      toast(liquidate ? '비상 정지: 모든 봇을 멈추고 전량 청산을 실행했습니다' : '비상 정지: 모든 봇을 멈췄습니다 (보유 종목 유지)');
      reloadSummary();
    } catch (e) { toastError(e); }
  };

  const page = resolve(route);
  const eng = summary && summary.engine;
  const clock = summary && summary.clock;
  const ctx = { meta, summary, reloadSummary, theme: effectiveTheme, themePref: theme, setTheme: setThemeState };
  if (!meta) return html`<div class="boot">불러오는 중…</div>`;
  return html`<${AppContext.Provider} value=${ctx}>
    <div class="shell">
      <aside class="sidebar">
        <div class="brand"><img src="icon.svg" alt="" />Javis Stock</div>
        <nav class="nav" aria-label="주 메뉴">
          ${NAV.map(([href, icon, label]) => html`<a key=${href} href=${`#${href}`} class=${page.nav === href ? 'active' : ''} aria-current=${page.nav === href ? 'page' : null}><${Icon} name=${icon} />${label}</a>`)}
        </nav>
        <div class="sidebar-foot">
          <div class="row"><span class=${`pulse ${eng && eng.running ? '' : 'off'}`}></span>${eng && eng.running ? '엔진 동작 중' : '엔진 정지'}</div>
          <div style="margin-top:4px">가상 연결 모드 · v${meta.version}</div>
        </div>
      </aside>
      <div class="main">
        <header class="topbar">
          ${page.back ? html`<a class="btn ghost sm" href=${page.back} aria-label="뒤로"><${Icon} name="back" /></a>` : null}
          <h1 class="grow ellipsis">${page.title}</h1>
          ${summary ? html`<a href="#/settings" class="badge nowrap" title="가상 시각 (설정에서 배속 변경)">
            <${Icon} name="clock" /><span class="hide-mobile">${dateOnly(summary.now)} </span><span class="num">${clockTime(summary.now)}</span>
            ${clock && clock.speed !== 1 ? html`<b>×${clock.speed}</b>` : null}
          </a>` : null}
          <button class="btn danger sm" onClick=${() => setKillOpen(true)} title="모든 봇을 즉시 멈춥니다"><${Icon} name="power" /><span class="hide-mobile">비상 정지</span></button>
        </header>
        <main class="content">
          ${offline ? html`<${Banner} kind="critical">서버에 연결할 수 없습니다. 서버가 실행 중인지 확인하세요.<//>` : null}
          ${eng && eng.halted ? html`<${Banner} kind="critical" action=${html`<button class="btn sm" onClick=${async () => { try { await post('/resume'); reloadSummary(); } catch (e) { toastError(e); } }}>정지 해제</button>`}>
            <b>신규 진입 정지 중</b> — ${eng.reason}. 해제 후 봇을 다시 시작해야 매매가 재개됩니다.<//>` : null}
          ${eng && eng.error ? html`<${Banner} kind="warning">엔진 오류: ${eng.error}<//>` : null}
          ${page.view}
        </main>
      </div>
      <nav class="bottomnav" aria-label="주 메뉴">
        ${NAV.map(([href, icon, , short]) => html`<a key=${href} href=${`#${href}`} class=${page.nav === href ? 'active' : ''}><${Icon} name=${icon} />${short}</a>`)}
      </nav>
    </div>
    ${killOpen ? html`<${Modal} title="비상 정지" onClose=${() => setKillOpen(false)}
      footer=${html`<button class="btn" onClick=${() => setKillOpen(false)}>취소</button>
        <button class="btn danger" onClick=${() => kill(false)}>정지만</button>
        <button class="btn danger solid" onClick=${() => kill(true)}>정지 + 전량 청산</button>`}>
      <p>모든 봇을 멈추고 신규 진입을 막습니다. 미체결 주문은 취소됩니다.</p>
      <ul class="muted" style="padding-left:18px;margin:10px 0 0">
        <li><b>정지만</b> — 보유 종목은 그대로 두고, 손절·익절 보호는 계속 동작합니다.</li>
        <li><b>정지 + 전량 청산</b> — 봇이 보유한 종목을 모두 시장가로 매도합니다. 장이 닫힌 시장은 다음 장 시작 때 매도합니다.</li>
      </ul>
    <//>` : null}
    <${Toasts} /><${DialogHost} />
  <//>`;
}

function Root() {
  const [auth, setAuth] = useState(null);
  const check = useCallback(() => get('/auth').then(setAuth).catch(() => setAuth({ authenticated: false, auth_required: true, offline: true })), []);
  useEffect(() => {
    setUnauthorizedHandler(() => { closeEvents(); setAuth({ authenticated: false, auth_required: true }); });
    check();
  }, []);
  if (!auth) return html`<div class="boot">불러오는 중…</div>`;
  if (!auth.authenticated) return html`<${Login} onDone=${check} /><${Toasts} />`;
  return html`<${Shell} />`;
}

render(html`<${Root} />`, document.getElementById('app'));
