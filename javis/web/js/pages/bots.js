// 자동매매 봇: 목록, 생성, 상세
import { html, useState, useContext, useEffect } from '../../vendor/preact-htm.js';
import { get, post, del } from '../api.js';
import { AppContext, Card, Modal, Field, MultiSelect, Pnl, PnlStat, Stat, Empty, Loading, ErrorBox, Icon, CondTree, Seg, useApi, toast, toastError, confirmDialog, navigate } from '../ui.js';
import { LineChart, PriceChart } from '../charts.js';
import { BotRow, TradeTable } from './dashboard.js';
import { won, qty, price, pct, dateTime, BROKER_LABEL, TF_LABEL, MARKET_LABEL } from '../format.js';

/** 봇 만들기 창. preset: {strategyId, params, symbols, timeframe} */
export function BotDialog({ preset = {}, onClose, onCreated }) {
  const { meta, summary, reloadSummary } = useContext(AppContext);
  const strategies = useApi('/strategies');
  const [strategyId, setStrategyId] = useState(preset.strategyId || '');
  const [kind, setKind] = useState(null);
  const [symbols, setSymbols] = useState(preset.symbols || null);
  const [timeframe, setTimeframe] = useState(preset.timeframe || '');
  const [capital, setCapital] = useState('');
  const [name, setName] = useState('');
  const [params, setParams] = useState(preset.params || null);
  const [start, setStart] = useState(true);
  const [busy, setBusy] = useState(false);
  const items = strategies.data ? strategies.data.items : [];
  const spec = items.find((s) => s.id === strategyId);

  useEffect(() => {
    if (!strategyId && items.length) setStrategyId(items[0].id);
  }, [items.length]);
  // 전략이 바뀌면 시장·종목·타임프레임 기본값을 맞춘다
  useEffect(() => {
    if (!spec) return;
    let k = spec.market === 'any' ? (kind || 'stock') : spec.market;
    if (preset.symbols && preset.symbols.length && strategyId === preset.strategyId) {
      const first = meta.symbols.find((s) => s.symbol === preset.symbols[0]);
      if (first) k = first.kind;
      setSymbols(preset.symbols);
    } else {
      setSymbols(meta.symbols.filter((s) => s.kind === k).map((s) => s.symbol));
    }
    setKind(k);
    setTimeframe(strategyId === preset.strategyId && preset.timeframe ? preset.timeframe : spec.timeframe);
    setParams(strategyId === preset.strategyId && preset.params ? preset.params : Object.fromEntries(Object.entries(spec.params).map(([k2, p]) => [k2, p.default])));
    setName(spec.name);
  }, [strategyId, !!spec]);

  const changeKind = (k) => { setKind(k); setSymbols(meta.symbols.filter((s) => s.kind === k).map((s) => s.symbol)); };
  const account = summary && kind ? summary.accounts.find((a) => a.kind === kind) : null;
  const free = account ? Math.max(account.unallocated_cash, 0) : 0;
  const submit = async () => {
    const cap = parseFloat(String(capital).replace(/,/g, ''));
    if (!(cap > 0)) { toast('배분 자본을 입력하세요', 'error'); return; }
    setBusy(true);
    try {
      const bot = await post('/bots', { name, strategy_id: strategyId, symbols, capital: cap, params, timeframe, start });
      toast(`봇을 만들었습니다${start ? ' — 매매를 시작합니다' : ''}`);
      reloadSummary();
      onCreated ? onCreated(bot) : onClose();
    } catch (e) { toastError(e); }
    setBusy(false);
  };

  return html`<${Modal} title="봇 만들기" onClose=${onClose}
    footer=${html`<button class="btn" onClick=${onClose}>취소</button><button class="btn primary" disabled=${busy || !spec || !symbols || !symbols.length} onClick=${submit}>만들기</button>`}>
    ${!strategies.data ? html`<${Loading} />` : html`<div class="stack">
      <${Field} label="전략">
        <select class="input" value=${strategyId} onChange=${(e) => setStrategyId(e.target.value)}>
          ${items.map((s) => html`<option key=${s.id} value=${s.id}>${s.name} (${MARKET_LABEL[s.market]}, ${TF_LABEL[s.timeframe] || s.timeframe})</option>`)}
        </select>
      <//>
      ${spec ? html`
        <div class="small muted">${spec.entry_text}</div>
        <div class="form-grid">
          <${Field} label="봇 이름"><input class="input" value=${name} onInput=${(e) => setName(e.target.value)} maxlength="60" /><//>
          <${Field} label="봉 단위">
            <select class="input" value=${timeframe} onChange=${(e) => setTimeframe(e.target.value)}>
              ${meta.timeframes.map((t) => html`<option key=${t} value=${t}>${TF_LABEL[t] || t}</option>`)}
            </select>
          <//>
        </div>
        ${spec.market === 'any' ? html`<${Field} label="시장"><${Seg} label="시장" value=${kind} onChange=${changeKind} options=${[['stock', '주식 (한국투자증권)'], ['crypto', '가상자산 (업비트)']]} /><//>` : null}
        <${Field} label=${`대상 종목 (${symbols ? symbols.length : 0}개 선택)`}>
          <${MultiSelect} value=${symbols || []} onChange=${setSymbols} options=${meta.symbols.filter((s) => s.kind === kind).map((s) => [s.symbol, s.name])} />
        <//>
        <${Field} label="배분 자본 (원)" hint=${`${account ? account.name : ''} 미배분 현금: ${won(free)}`}>
          <div class="row">
            <input class="input num grow" inputmode="numeric" placeholder="예: 2000000" value=${capital} onInput=${(e) => setCapital(e.target.value)} />
            ${[0.25, 0.5, 1].map((r) => html`<button key=${r} class="btn sm" onClick=${() => setCapital(String(Math.floor(free * r)))}>${r * 100}%</button>`)}
          </div>
        <//>
        ${params && Object.keys(spec.params).length ? html`<${Field} label="전략 파라미터">
          <div class="form-grid">${Object.entries(spec.params).map(([k, p]) => html`<label key=${k} class="field">
            <span class="hint">${p.desc || k}</span>
            <input class="input sm num" type="number" step=${p.step} value=${params[k]} onInput=${(e) => setParams({ ...params, [k]: parseFloat(e.target.value) })} />
          </label>`)}</div>
        <//>` : null}
        <label class="check"><input type="checkbox" checked=${start} onChange=${(e) => setStart(e.target.checked)} />만든 뒤 바로 매매 시작</label>
      ` : null}
    </div>`}
  <//>`;
}

export function BotsPage({ query }) {
  const { summary, reloadSummary } = useContext(AppContext);
  const [open, setOpen] = useState(query.get('new') === '1');
  if (!summary) return html`<${Loading} />`;
  const total = summary.bots.reduce((n, b) => n + b.equity, 0);
  const pnl = summary.bots.reduce((n, b) => n + b.pnl, 0);
  return html`<div class="stack">
    <div class="row between wrap">
      <div class="row" style="gap:18px">
        <${Stat} label="봇 운용 자산">${won(total)}<//>
        <${PnlStat} label="봇 누적 손익" value=${pnl} />
      </div>
      <button class="btn primary" onClick=${() => setOpen(true)}><${Icon} name="plus" />봇 만들기</button>
    </div>
    <${Card} flush>
      ${summary.bots.length
        ? html`<div class="list">${summary.bots.map((b) => html`<${BotRow} key=${b.id} bot=${b} onChange=${reloadSummary} />`)}</div>`
        : html`<${Empty}>봇이 없습니다. 전략과 종목, 자본을 정해 봇을 만들면 가상 계좌로 자동매매를 시작합니다.<//>`}
    <//>
    <p class="hint">봇은 봉이 마감될 때마다 전략을 평가해 매매합니다. 정지된 봇도 보유 종목의 손절·익절 보호는 계속 동작합니다.</p>
    ${open ? html`<${BotDialog} onClose=${() => { setOpen(false); if (query.get('new')) navigate('/bots'); }} onCreated=${(bot) => { setOpen(false); navigate(`/bots/${bot.id}`); }} />` : null}
  </div>`;
}

export function BotDetail({ id }) {
  const { reloadSummary } = useContext(AppContext);
  const bot = useApi(`/bots/${id}`, { interval: 3000, events: ['trade', 'bot'] });
  const trades = useApi('/trades', { params: { bot_id: id, limit: 100 }, events: ['trade'] });
  const [symbol, setSymbol] = useState(null);
  const b = bot.data;
  const sym = symbol || (b && (b.positions[0] ? b.positions[0].symbol : b.symbols[0]));
  const candles = useApi(b && sym ? '/candles' : null, { params: { symbol: sym, tf: b ? b.timeframe : '1d', count: 300, bot_id: id }, interval: 5000 });
  if (bot.error && !b) return html`<${ErrorBox} error=${bot.error} />`;
  if (!b) return html`<${Loading} />`;
  const running = b.status === 'running';
  const act = async (action) => {
    try { await post(`/bots/${id}/${action}`); bot.reload(); reloadSummary(); } catch (e) { toastError(e); }
  };
  const liquidate = async () => {
    if (await confirmDialog({ title: '보유 종목 청산', danger: true, confirmText: '전량 청산', message: `'${b.name}' 봇이 보유한 ${b.positions.length}개 종목을 모두 시장가로 매도합니다.` })) act('liquidate');
  };
  const remove = async () => {
    if (!(await confirmDialog({ title: '봇 삭제', danger: true, confirmText: '삭제', message: `'${b.name}' 봇을 삭제합니다. 체결 내역은 남습니다.` }))) return;
    try { await del(`/bots/${id}`); reloadSummary(); navigate('/bots'); } catch (e) { toastError(e); }
  };
  return html`<div class="stack">
    <div class="row between wrap">
      <div>
        <div class="row"><span class=${`pulse ${running ? '' : 'off'}`}></span><h2 style="font-size:20px">${b.name}</h2>
          <span class=${`badge ${running ? 'good' : ''}`}>${running ? '실행 중' : '정지'}</span></div>
        <div class="muted small" style="margin-top:2px">${BROKER_LABEL[b.broker]} · <a href=${`#/strategies/s/${b.strategy_id}`} style="text-decoration:underline">${b.strategy_name}</a> · ${TF_LABEL[b.timeframe] || b.timeframe} · 최근 평가 ${dateTime(b.last_eval_ts)}</div>
      </div>
      <div class="row wrap">
        ${running ? html`<button class="btn" onClick=${() => act('stop')}><${Icon} name="stop" />정지</button>`
          : html`<button class="btn primary" onClick=${() => act('start')}><${Icon} name="play" />시작</button>`}
        <button class="btn" disabled=${!b.positions.length} onClick=${liquidate}>전량 청산</button>
        <button class="btn danger" disabled=${b.positions.length > 0} title=${b.positions.length ? '보유 종목을 먼저 청산하세요' : ''} onClick=${remove}><${Icon} name="trash" />삭제</button>
      </div>
    </div>

    <${Card}>
      <div class="stats">
        <${Stat} label="평가금액" sub=${`배분 자본 ${won(b.capital)}`}>${won(b.equity)}<//>
        <${PnlStat} label="누적 손익" value=${b.pnl} percent=${b.pnl_pct} />
        <${PnlStat} label="실현 손익" value=${b.realized_pnl} />
        <${Stat} label="거래 / 승률">${b.n_trades}회 · ${b.win_rate_pct === null ? '-' : pct(b.win_rate_pct, 0, false)}<//>
        <${Stat} label="현금">${won(b.cash)}<//>
        <${Stat} label="수수료·세금">${won(b.fees)}<//>
      </div>
    <//>

    ${b.deferred.length ? html`<div class="banner info"><${Icon} name="clock" /><span>다음 장 시작 시 주문 예정: ${b.deferred.map((d) => `${d.name} ${d.side === 'buy' ? '매수' : '매도'}`).join(', ')}</span></div>` : null}

    <${Card} flush title="보유 종목">
      ${b.positions.length ? html`<div class="table-wrap"><table class="tbl">
        <thead><tr><th>종목</th><th class="right">수량</th><th class="right">진입가</th><th class="right">현재가</th><th class="right">손익</th><th class="right">손절선</th><th class="right">익절선</th><th>진입</th></tr></thead>
        <tbody>${b.positions.map((p) => html`<tr key=${p.symbol} class="click" onClick=${() => setSymbol(p.symbol)}>
          <td class="sym-name">${p.name}</td><td class="right num">${qty(p.qty)}</td><td class="right num">${price(p.entry_price)}</td>
          <td class="right num">${price(p.price)}</td><td class="right"><${Pnl} value=${p.pnl} percent=${p.pnl_pct} /></td>
          <td class="right num">${p.stop_price ? price(p.stop_price) : '-'}</td><td class="right num">${p.take_price ? price(p.take_price) : '-'}</td>
          <td class="muted nowrap num">${dateTime(p.entry_ts)}</td>
        </tr>`)}</tbody>
      </table></div>` : html`<${Empty}>보유 종목 없음 — 진입 신호를 기다리는 중<//>`}
    <//>

    <${Card} flush title="종목 차트" sub="전략 지표와 이 봇의 매매 시점">
      <div style="padding:0 12px 8px"><div class="chips">${b.symbols.map((s) => html`<span key=${s} class=${`chip ${s === sym ? 'on' : ''}`} role="button" tabindex="0" onClick=${() => setSymbol(s)}>${b.symbol_names[s]}</span>`)}</div></div>
      ${candles.data ? html`<${PriceChart} candles=${candles.data.candles} indicators=${candles.data.indicators} trades=${candles.data.trades || []} signals=${candles.data.signals} height=${340} />` : html`<${Loading} />`}
    <//>

    <div class="grid cols-2">
      <${Card} title="봇 평가금액 추이">
        ${b.equity_series.length > 1 ? html`<${LineChart} height=${200} series=${[{ name: '평가금액', data: b.equity_series, area: true }]} baseline=${b.capital} />` : html`<${Empty}>기록이 쌓이면 표시됩니다<//>`}
      <//>
      <${Card} title="전략 조건" sub=${Object.keys(b.params).length ? Object.entries(b.params).map(([k, v]) => `${k}=${v}`).join(', ') : null}>
        <div class="stack">
          <div><div class="label" style="margin-bottom:6px">진입</div><${CondTree} node=${b.describe.entry} /></div>
          <div><div class="label" style="margin-bottom:6px">청산</div><${CondTree} node=${b.describe.exit} /></div>
          <div class="chips">${b.describe.risk.map((r) => html`<span key=${r} class="tag">${r}</span>`)}</div>
        </div>
      <//>
    </div>

    <${Card} flush title="체결 내역"><${TradeTable} items=${trades.data ? trades.data.items : []} /><//>
  </div>`;
}
