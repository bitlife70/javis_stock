// 전략: 라이브러리, 상세(조건·백테스트·차트), 탐색·AI 탭 연결
import { html, useState, useContext, useEffect } from '../../vendor/preact-htm.js';
import { post, del } from '../api.js';
import { AppContext, Card, Seg, Stat, Pnl, Empty, Loading, ErrorBox, Icon, CondTree, Field, Banner, useApi, toast, toastError, confirmDialog, navigate } from '../ui.js';
import { LineChart, PriceChart } from '../charts.js';
import { BotDialog } from './bots.js';
import { ExploreTab } from './explore.js';
import { AiTab } from './ai.js';
import { won, pct, num, price, qty, dateOnly, dateTime, MARKET_LABEL, TF_LABEL, AUTHOR_LABEL } from '../format.js';

const EXIT_REASON = { exit_signal: '청산 신호', stop_loss: '손절', trailing_stop: '추적 손절', take_profit: '익절', time_exit: '기간 만료', end: '기간 종료' };

export function StrategyBadges({ s }) {
  return html`<span class="badge">${MARKET_LABEL[s.market]}</span><span class="badge">${TF_LABEL[s.timeframe] || s.timeframe}</span>
    <span class=${`badge ${s.author === 'claude' ? 'accent' : ''}`}>${s.author === 'claude' ? html`<${Icon} name="spark" />` : null}${AUTHOR_LABEL[s.author] || s.author}</span>`;
}

export function MetricsGrid({ m }) {
  const v = (x, f) => (x === null || x === undefined ? '-' : f(x));
  return html`<div class="stats">
    <${Stat} label="총 수익률" sub=${m.benchmark_return_pct === null ? null : `단순 보유 ${pct(m.benchmark_return_pct)}`}><${Pnl} percent=${m.total_return_pct} /><//>
    <${Stat} label="최대 낙폭 (MDD)">${v(m.mdd_pct, (x) => `-${x.toFixed(2)}%`)}<//>
    <${Stat} label="샤프 지수">${v(m.sharpe, (x) => num(x))}<//>
    <${Stat} label="거래 수" sub=${m.avg_holding_bars === null ? null : `평균 ${num(m.avg_holding_bars, 1)}봉 보유`}>${m.n_trades}회<//>
    <${Stat} label="승률">${v(m.win_rate_pct, (x) => pct(x, 1, false))}<//>
    <${Stat} label="손익비 (PF)">${v(m.profit_factor, (x) => num(x))}<//>
    <${Stat} label="평균 손익" sub=${m.avg_win_pct === null ? null : `익 ${pct(m.avg_win_pct)} / 손 ${m.avg_loss_pct === null ? '-' : pct(m.avg_loss_pct)}`}>${v(m.avg_trade_pct, (x) => pct(x))}<//>
    <${Stat} label="수수료·세금" sub=${`시장 노출 ${m.exposure_pct}%`}>${won(m.fees_paid)}<//>
  </div>`;
}

export function SimWarning() {
  return html`<${Banner} kind="warning">가상(합성) 시세로 계산한 결과입니다. 시스템 동작 확인용이며 실제 시장에서의 수익을 뜻하지 않습니다. 실제 시세가 연결되면 같은 화면에서 실데이터로 검증할 수 있습니다.<//>`;
}

export function EquityChart({ result, height = 220 }) {
  return html`<${LineChart} height=${height} series=${[
    { name: '전략', data: result.equity, area: true },
    { name: '단순 보유', data: result.benchmark, muted: true },
  ]} />`;
}

function BacktestPanel({ s }) {
  const [market, setMarket] = useState(s.market === 'crypto' ? 'crypto' : 'stock');
  const [span, setSpan] = useState('m');
  const [params, setParams] = useState(() => Object.fromEntries(Object.entries(s.params).map(([k, p]) => [k, p.default])));
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const daily = s.timeframe === '1d';
  const bars = daily ? { s: 250, m: 500, l: 750 }[span] : { s: 1000, m: 2000, l: 4000 }[span];
  const run = async () => {
    setBusy(true);
    try { setResult(await post('/backtest', { strategy_id: s.id, market, bars, params })); } catch (e) { toastError(e); }
    setBusy(false);
  };
  useEffect(() => { run(); }, []);
  return html`<${Card} title="백테스트" sub="수수료·세금·슬리피지 반영, 다음 봉 시가 체결">
    <div class="stack">
      <div class="row wrap">
        ${s.market === 'any' ? html`<${Seg} label="시장" value=${market} onChange=${setMarket} options=${[['stock', '주식'], ['crypto', '가상자산']]} />` : null}
        <${Seg} label="기간" value=${span} onChange=${setSpan} options=${daily ? [['s', '1년'], ['m', '2년'], ['l', '3년']] : [['s', '1,000봉'], ['m', '2,000봉'], ['l', '4,000봉']]} />
        <button class="btn primary sm" disabled=${busy} onClick=${run}>${busy ? html`<div class="spinner"></div>` : null}실행</button>
      </div>
      ${Object.keys(s.params).length ? html`<div class="form-grid">${Object.entries(s.params).map(([k, p]) => html`<label key=${k} class="field">
        <span class="hint">${p.desc || k} (${p.min}~${p.max})</span>
        <input class="input sm num" type="number" step=${p.step} value=${params[k]} onInput=${(e) => setParams({ ...params, [k]: parseFloat(e.target.value) })} />
      </label>`)}</div>` : null}
      ${result ? html`
        <${SimWarning} />
        <${MetricsGrid} m=${result.metrics} />
        <${EquityChart} result=${result} />
        <div class="hint">${dateOnly(result.meta.start_ts)} ~ ${dateOnly(result.meta.end_ts)} · ${result.meta.symbols.length}종목 · 초기 자본 ${won(result.meta.capital)}</div>
        <details>
          <summary class="label" style="cursor:pointer">거래 내역 ${result.trades.length}건 · 종목별 손익</summary>
          <div class="table-wrap" style="margin-top:8px"><table class="tbl">
            <thead><tr><th>종목</th><th class="right">거래</th><th class="right">승</th><th class="right">손익</th></tr></thead>
            <tbody>${result.per_symbol.map((p) => html`<tr key=${p.symbol}><td>${p.name}</td><td class="right num">${p.trades}</td><td class="right num">${p.wins}</td><td class="right"><${Pnl} value=${p.pnl} /></td></tr>`)}</tbody>
          </table></div>
          <div class="table-wrap" style="margin-top:8px;max-height:320px;overflow-y:auto"><table class="tbl">
            <thead><tr><th>종목</th><th>진입</th><th>청산</th><th class="right">진입가</th><th class="right">청산가</th><th class="right">손익</th><th>사유</th></tr></thead>
            <tbody>${result.trades.slice().reverse().map((t, i) => html`<tr key=${i}>
              <td>${t.name}</td><td class="num muted nowrap">${dateTime(t.entry_ts)}</td><td class="num muted nowrap">${dateTime(t.exit_ts)}</td>
              <td class="right num">${price(t.entry_price)}</td><td class="right num">${price(t.exit_price)}</td>
              <td class="right"><${Pnl} percent=${t.pnl_pct} /></td><td class="muted nowrap">${EXIT_REASON[t.reason] || t.reason}</td>
            </tr>`)}</tbody>
          </table></div>
        </details>
      ` : busy ? html`<${Loading} />` : null}
    </div>
  <//>`;
}

function ChartPreview({ s }) {
  const { meta } = useContext(AppContext);
  const kinds = s.market === 'any' ? ['stock', 'crypto'] : [s.market];
  const options = meta.symbols.filter((x) => kinds.includes(x.kind));
  const [symbol, setSymbol] = useState(options[0].symbol);
  const candles = useApi('/candles', { params: { symbol, tf: s.timeframe, count: 400, strategy_id: s.id }, interval: 10000 });
  return html`<${Card} flush title="차트에서 보기" sub="▲ 진입 신호 · ▼ 청산 신호"
    action=${html`<select class="input sm" style="width:auto" aria-label="종목" value=${symbol} onChange=${(e) => setSymbol(e.target.value)}>
      ${options.map((o) => html`<option key=${o.symbol} value=${o.symbol}>${o.name}</option>`)}</select>`}>
    ${candles.data ? html`<${PriceChart} candles=${candles.data.candles} indicators=${candles.data.indicators} signals=${candles.data.signals} height=${340} />` : html`<${Loading} />`}
  <//>`;
}

export function StrategyDetail({ id }) {
  const { data: s, error } = useApi(`/strategies/${id}`);
  const [botOpen, setBotOpen] = useState(false);
  const [showJson, setShowJson] = useState(false);
  if (error) return html`<${ErrorBox} error=${error} />`;
  if (!s) return html`<${Loading} />`;
  const remove = async () => {
    if (!(await confirmDialog({ title: '전략 삭제', danger: true, confirmText: '삭제', message: `'${s.name}' 전략을 삭제합니다. 이미 만든 봇에는 영향이 없습니다.` }))) return;
    try { await del(`/strategies/${id}`); toast('삭제했습니다'); navigate('/strategies'); } catch (e) { toastError(e); }
  };
  return html`<div class="stack">
    <div class="row between wrap" style="align-items:flex-start">
      <div class="grow" style="min-width:240px">
        <h2 style="font-size:20px">${s.name}</h2>
        <div class="row wrap" style="margin:6px 0"><${StrategyBadges} s=${s} />${s.tags.map((t) => html`<span key=${t} class="tag">${t}</span>`)}</div>
        <p class="muted">${s.description}</p>
      </div>
      <div class="row wrap">
        <button class="btn primary" onClick=${() => setBotOpen(true)}><${Icon} name="bot" />이 전략으로 봇 만들기</button>
        <a class="btn" href=${`#/strategies/ai?base=${encodeURIComponent(s.id)}`}><${Icon} name="spark" />Claude로 개선</a>
        <a class="btn" href=${`#/strategies/new?from=${encodeURIComponent(s.id)}`}><${Icon} name="edit" />${s.source === 'user' ? '편집' : '복제해서 편집'}</a>
        ${s.source === 'user' ? html`<button class="btn danger" onClick=${remove} aria-label="삭제"><${Icon} name="trash" /></button>` : null}
      </div>
    </div>
    <div class="grid cols-2">
      <${Card} title="매매 규칙" action=${html`<button class="btn ghost sm" onClick=${() => setShowJson(!showJson)}>${showJson ? '규칙 보기' : 'JSON 보기'}</button>`}>
        ${showJson ? html`<pre class="json">${JSON.stringify(s.spec, null, 2)}</pre>` : html`<div class="stack">
          <div><div class="label" style="margin-bottom:6px">진입 (매수)</div><${CondTree} node=${s.entry} /></div>
          <div><div class="label" style="margin-bottom:6px">청산 (매도)</div><${CondTree} node=${s.exit} /></div>
          <div><div class="label" style="margin-bottom:6px">리스크 관리</div><div class="chips">${s.risk.map((r) => html`<span key=${r} class="tag">${r}</span>`)}</div></div>
          <div><div class="label" style="margin-bottom:6px">사용 지표</div><div class="chips">${s.indicators.map((i) => html`<span key=${i.id} class="tag">${i.label}</span>`)}</div></div>
          ${Object.keys(s.params).length ? html`<div><div class="label" style="margin-bottom:6px">탐색 파라미터</div>
            <dl class="kv">${Object.entries(s.params).map(([k, p]) => html`<dt key=${k}>${p.desc || k}</dt><dd>${p.default} <span class="faint">(${p.min}~${p.max})</span></dd>`)}</dl></div>` : null}
        </div>`}
      <//>
      <${BacktestPanel} s=${s} />
    </div>
    <${ChartPreview} s=${s} />
    ${botOpen ? html`<${BotDialog} preset=${{ strategyId: s.id }} onClose=${() => setBotOpen(false)} onCreated=${(b) => navigate(`/bots/${b.id}`)} />` : null}
  </div>`;
}

function Library() {
  const { data, error } = useApi('/strategies');
  const [filter, setFilter] = useState('all');
  if (error) return html`<${ErrorBox} error=${error} />`;
  if (!data) return html`<${Loading} />`;
  const items = data.items.filter((s) => filter === 'all' || (filter === 'mine' ? s.source === 'user' : s.market === filter || s.market === 'any'));
  return html`<div class="stack">
    <div class="row between wrap">
      <${Seg} label="필터" value=${filter} onChange=${setFilter} options=${[['all', '전체'], ['stock', '주식'], ['crypto', '가상자산'], ['mine', '내 전략']]} />
      <a class="btn" href="#/strategies/new"><${Icon} name="plus" />직접 만들기</a>
    </div>
    ${data.invalid.length ? html`<${Banner} kind="warning">불러오지 못한 전략 파일 ${data.invalid.length}개: ${data.invalid.map((x) => `${x.file} (${x.errors[0]})`).join(', ')}<//>` : null}
    ${items.length ? html`<div class="grid auto">${items.map((s) => html`<a key=${s.id} class="card" href=${`#/strategies/s/${s.id}`} style="display:flex;flex-direction:column;gap:8px">
      <div class="row between"><b class="ellipsis">${s.name}</b></div>
      <div class="row wrap"><${StrategyBadges} s=${s} /></div>
      <p class="muted small" style="display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden">${s.description}</p>
      <div class="chips" style="margin-top:auto">${s.tags.slice(0, 4).map((t) => html`<span key=${t} class="tag">${t}</span>`)}</div>
    </a>`)}</div>` : html`<${Empty}>조건에 맞는 전략이 없습니다<//>`}
  </div>`;
}

export function StrategiesPage({ tab, query }) {
  const tabs = [['library', '라이브러리'], ['explore', '전략 탐색'], ['ai', 'Claude로 만들기']];
  return html`<div class="stack">
    <${Seg} label="전략 메뉴" value=${tab} onChange=${(t) => navigate(t === 'library' ? '/strategies' : `/strategies/${t}`)} options=${tabs} />
    ${tab === 'explore' ? html`<${ExploreTab} />` : tab === 'ai' ? html`<${AiTab} base=${query.get('base')} />` : html`<${Library} />`}
  </div>`;
}
