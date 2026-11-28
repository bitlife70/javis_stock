// 공용 컴포넌트와 훅
import { html, useState, useEffect, useRef, useCallback, createContext } from '../vendor/preact-htm.js';
import { get, subscribe } from './api.js';
import { pct, signedWon, dir, arrow } from './format.js';

export const AppContext = createContext({});

// ---------- 아이콘 ----------
const ICONS = {
  home: 'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
  market: 'M4 19V5M4 19h16M8 15v-4M12 15V8M16 15v-6M20 15v-3',
  strategy: 'M12 3 3 8l9 5 9-5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5',
  bot: 'M9 3h6M12 3v4M5 7h14a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1zM9 12v2M15 12v2',
  history: 'M4 6h16M4 12h16M4 18h10',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z',
  alert: 'M12 9v4M12 17h.01M10.3 3.9 2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z',
  info: 'M12 16v-4M12 8h.01M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z',
  play: 'M7 4v16l13-8z',
  stop: 'M6 6h12v12H6z',
  plus: 'M12 5v14M5 12h14',
  trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
  spark: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z',
  search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3',
  back: 'M15 18l-6-6 6-6',
  power: 'M12 3v9M6.3 6.3a8 8 0 1 0 11.4 0',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2',
  check: 'M5 12l5 5L20 7',
  edit: 'M4 20h4L19 9l-4-4L4 16zM14 6l4 4',
};
export function Icon({ name }) {
  return html`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${ICONS[name] || ''} /></svg>`;
}

// ---------- 토스트 ----------
let pushToast = () => {};
export function toast(message, kind = 'info') { pushToast({ message: String(message), kind, id: Math.random() }); }
export function toastError(e) {
  const extra = e && e.errors && e.errors.length ? `\n· ${e.errors.slice(0, 4).join('\n· ')}` : '';
  toast((e && e.message ? e.message : String(e)) + extra, 'error');
}
export function Toasts() {
  const [items, setItems] = useState([]);
  useEffect(() => {
    pushToast = (t) => {
      setItems((cur) => [...cur.slice(-3), t]);
      setTimeout(() => setItems((cur) => cur.filter((x) => x.id !== t.id)), t.kind === 'error' ? 6000 : 3200);
    };
  }, []);
  return html`<div class="toasts" role="status" aria-live="polite">${items.map((t) => html`<div key=${t.id} class=${`toast ${t.kind}`}>${t.message}</div>`)}</div>`;
}

// ---------- 모달·확인 창 ----------
export function Modal({ title, onClose, children, footer, wide }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose && onClose(); };
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
    return () => { document.removeEventListener('keydown', onKey); document.body.style.overflow = ''; };
  }, []);
  return html`<div class="overlay" onMouseDown=${(e) => { if (e.target === e.currentTarget && onClose) onClose(); }}>
    <div class=${`modal ${wide ? 'wide' : ''}`} role="dialog" aria-modal="true" aria-label=${title}>
      <div class="modal-head"><h2>${title}</h2><button class="x-btn" aria-label="닫기" onClick=${onClose}>×</button></div>
      <div class="modal-body">${children}</div>
      ${footer ? html`<div class="modal-foot">${footer}</div>` : null}
    </div>
  </div>`;
}

let openDialog = () => Promise.resolve(false);
export function confirmDialog(opts) { return openDialog(opts); }
export function DialogHost() {
  const [dlg, setDlg] = useState(null);
  useEffect(() => {
    openDialog = (opts) => new Promise((resolve) => setDlg({ ...opts, resolve }));
  }, []);
  if (!dlg) return null;
  const close = (v) => { dlg.resolve(v); setDlg(null); };
  return html`<${Modal} title=${dlg.title} onClose=${() => close(false)}
    footer=${html`<button class="btn" onClick=${() => close(false)}>취소</button>
      <button class=${`btn ${dlg.danger ? 'danger solid' : 'primary'}`} onClick=${() => close(true)}>${dlg.confirmText || '확인'}</button>`}>
    <p style="white-space:pre-line">${dlg.message}</p>
  <//>`;
}

// ---------- 데이터 훅 ----------
// path가 null이면 요청하지 않는다. events에 적은 서버 이벤트가 오면 다시 불러온다.
export function useApi(path, { params, interval, events, deps = [] } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: !!path });
  const key = path ? path + JSON.stringify(params || {}) : null;
  const seq = useRef(0);
  const load = useCallback(async (quiet) => {
    if (!path) return;
    const my = ++seq.current;
    if (!quiet) setState((s) => ({ ...s, loading: true }));
    try {
      const data = await get(path, params);
      if (my === seq.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (my === seq.current) setState((s) => ({ data: quiet ? s.data : null, error, loading: false }));
    }
  }, [key]);
  useEffect(() => {
    if (!path) { setState({ data: null, error: null, loading: false }); return undefined; }
    load(false);
    let timer = null;
    if (interval) timer = setInterval(() => { if (!document.hidden) load(true); }, interval);
    let unsub = null;
    if (events && events.length) {
      let pending = null;
      unsub = subscribe((msg) => {
        if (!events.includes(msg.type) || pending) return;
        pending = setTimeout(() => { pending = null; load(true); }, 400);
      });
    }
    return () => { if (timer) clearInterval(timer); if (unsub) unsub(); seq.current++; };
  }, [key, interval, ...deps]);
  return { ...state, reload: () => load(true) };
}

// ---------- 작은 컴포넌트 ----------
export function Card({ title, sub, action, children, flush, style }) {
  return html`<section class=${`card ${flush ? 'flush' : ''}`} style=${style}>
    ${title ? html`<div class="card-head"><div><div class="card-title">${title}</div>${sub ? html`<div class="card-sub">${sub}</div>` : null}</div>${action || null}</div>` : null}
    ${children}
  </section>`;
}

export function Seg({ options, value, onChange, label }) {
  return html`<div class="seg" role="tablist" aria-label=${label}>
    ${options.map((o) => {
      const [v, text] = Array.isArray(o) ? o : [o, o];
      return html`<button key=${v} role="tab" aria-selected=${v === value} class=${v === value ? 'on' : ''} onClick=${() => onChange(v)}>${text}</button>`;
    })}
  </div>`;
}

export function Empty({ children }) { return html`<div class="empty">${children}</div>`; }
export function Loading() { return html`<div class="empty"><div class="row" style="justify-content:center"><div class="spinner"></div> 불러오는 중…</div></div>`; }
export function ErrorBox({ error }) {
  return html`<div class="banner critical"><${Icon} name="alert" /><span>${error.message}</span></div>`;
}

// 손익 표시: 부호 + 방향 색 (상승 빨강 / 하락 파랑). 색에만 의존하지 않도록 부호·화살표를 함께 쓴다.
export function Pnl({ value, percent, digits = 2 }) {
  const hasValue = value !== undefined && value !== null;
  const hasPct = percent !== undefined && percent !== null;
  const basis = hasValue ? value : percent;
  const mark = arrow(basis);
  const pctText = hasPct ? `${mark ? `${mark} ` : ''}${pct(Math.abs(percent), digits, false)}` : '';
  const text = hasValue ? signedWon(value) + (hasPct ? ` (${pctText})` : '') : pctText || '-';
  return html`<span class=${`delta num ${dir(basis)}`}>${text}</span>`;
}
export function Change({ value, digits = 2 }) {
  const mark = arrow(value);
  return html`<span class=${`delta num ${dir(value)}`}>${mark ? `${mark} ` : ''}${pct(Math.abs(value || 0), digits, false)}</span>`;
}

// 손익 수치 타일: 금액은 본문, 비율은 아랫줄 (좁은 칸에서도 겹치지 않게)
export function PnlStat({ label, value, percent }) {
  return html`<div><div class="stat-label">${label}</div>
    <div class=${`stat-value num ${dir(value)}`}>${signedWon(value)}</div>
    ${percent !== undefined && percent !== null ? html`<div class="stat-sub"><${Change} value=${percent} /></div>` : null}</div>`;
}

export function Stat({ label, children, sub }) {
  return html`<div><div class="stat-label">${label}</div><div class="stat-value">${children}</div>${sub ? html`<div class="stat-sub">${sub}</div>` : null}</div>`;
}

export function Banner({ kind = 'info', children, action }) {
  return html`<div class=${`banner ${kind}`} role=${kind === 'critical' ? 'alert' : 'note'}>
    <${Icon} name=${kind === 'info' ? 'info' : 'alert'} /><span class="grow">${children}</span>${action || null}
  </div>`;
}

export function SimNote() {
  return html`<span class="badge" title="실제 시세가 아닌 가상(합성) 시세입니다">가상 시세</span>`;
}

// 조건 트리 (전략 진입/청산 조건)
export function CondTree({ node }) {
  if (!node) return html`<div class="faint small">조건 없음</div>`;
  if (node.kind === 'cond') return html`<div class="cond">${node.text}</div>`;
  const label = node.kind === 'all' ? '모두 충족' : node.kind === 'any' ? '하나라도 충족' : '다음이 아님';
  return html`<div class="cond-group"><div class="cond-kind">${label}</div>${node.children.map((c, i) => html`<${CondTree} key=${i} node=${c} />`)}</div>`;
}

// 작은 추세선 (표 안에서 쓰는 스파크라인)
export function Sparkline({ series, width = 96, height = 28 }) {
  if (!series || series.length < 2) return html`<span class="faint">-</span>`;
  const ys = series.map((p) => p[1]);
  const lo = Math.min(...ys), hi = Math.max(...ys);
  const span = hi - lo || 1;
  const pts = ys.map((y, i) => `${(i / (ys.length - 1) * (width - 2) + 1).toFixed(1)},${(height - 2 - (y - lo) / span * (height - 4)).toFixed(1)}`).join(' ');
  const up = ys[ys.length - 1] >= ys[0];
  return html`<svg class="spark" width=${width} height=${height} viewBox=${`0 0 ${width} ${height}`} role="img" aria-label=${up ? '상승 추세' : '하락 추세'}>
    <polyline points=${pts} fill="none" stroke=${up ? 'var(--up-mark)' : 'var(--down-mark)'} stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" />
  </svg>`;
}

export function MultiSelect({ options, value, onChange }) {
  const set = new Set(value);
  const toggle = (v) => { const next = new Set(set); if (next.has(v)) next.delete(v); else next.add(v); onChange(options.map((o) => o[0]).filter((x) => next.has(x))); };
  return html`<div class="chips">
    ${options.map(([v, text]) => html`<span key=${v} role="checkbox" tabindex="0" aria-checked=${set.has(v)} class=${`chip ${set.has(v) ? 'on' : ''}`}
      onClick=${() => toggle(v)} onKeyDown=${(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); toggle(v); } }}>${text}</span>`)}
  </div>`;
}

// 라벨 + 입력 묶음. 첫 번째 입력 요소에 라벨을 연결해 화면 낭독기·키보드에서도 이름이 읽히게 한다.
export function Field({ label, hint, children }) {
  const ref = useRef(null);
  const id = useRef(`f${Math.random().toString(36).slice(2, 9)}`).current;
  const first = () => (ref.current ? ref.current.querySelector('input, select, textarea') : null);
  useEffect(() => {
    const el = first();
    if (el && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')) el.setAttribute('aria-labelledby', id);
  });
  return html`<div class="field" ref=${ref}>
    <label id=${id} onClick=${() => { const el = first(); if (el) el.focus(); }}>${label}</label>
    ${children}${hint ? html`<div class="hint">${hint}</div>` : null}
  </div>`;
}

export function navigate(path) { location.hash = path; }
