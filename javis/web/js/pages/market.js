// 시장: 종목 시세 목록, 종목 차트, 수동 주문
import { html, useState, useContext, useEffect } from '../../vendor/preact-htm.js';
import { post } from '../api.js';
import { AppContext, Card, Seg, Change, Empty, Loading, ErrorBox, Field, useApi, toast, toastError, SimNote } from '../ui.js';
import { PriceChart } from '../charts.js';
import { price, won, qty, wonCompact, dir, signedWon, TF_LABEL } from '../format.js';

export function MarketList() {
  const [kind, setKind] = useState(() => { try { return sessionStorage.getItem('javis-market-kind') || 'stock'; } catch (e) { return 'stock'; } });
  const { data, error } = useApi('/markets', { interval: 3000 });
  const setK = (k) => { setKind(k); try { sessionStorage.setItem('javis-market-kind', k); } catch (e) { /* 무시 */ } };
  if (error && !data) return html`<${ErrorBox} error=${error} />`;
  if (!data) return html`<${Loading} />`;
  const items = data.items.filter((s) => s.kind === kind);
  const open = items.length && items[0].is_open;
  return html`<div class="stack">
    <div class="row between wrap">
      <${Seg} label="시장 선택" value=${kind} onChange=${setK} options=${[['stock', 'KOSPI · KOSDAQ'], ['crypto', '가상자산']]} />
      <div class="row"><span class=${`badge ${open ? 'good' : ''}`}><span class="dot"></span>${kind === 'crypto' ? '24시간 거래' : open ? '장중' : '장 마감'}</span><${SimNote} /></div>
    </div>
    <${Card} flush>
      <div class="table-wrap"><table class="tbl">
        <thead><tr><th>종목</th><th class="right">현재가</th><th class="right">전일 대비</th><th class="right hide-mobile">고가</th><th class="right hide-mobile">저가</th><th class="right hide-mobile">거래대금</th></tr></thead>
        <tbody>${items.map((s) => html`<tr key=${s.symbol} class="click" onClick=${() => { location.hash = `/market/${encodeURIComponent(s.symbol)}`; }}>
          <td><div class="sym-name">${s.name}</div><div class="sym-code">${s.symbol} · ${s.market === 'KRW' ? '업비트' : s.market}</div></td>
          <td class=${`right num ${dir(s.change)}`} style="font-weight:600">${price(s.price)}</td>
          <td class="right"><${Change} value=${s.change_pct} /><div class=${`small num ${dir(s.change)}`}>${signedWon(s.change).replace('원', '')}</div></td>
          <td class="right num hide-mobile">${price(s.high)}</td>
          <td class="right num hide-mobile">${price(s.low)}</td>
          <td class="right num hide-mobile muted">${wonCompact(s.volume * s.price)}</td>
        </tr>`)}</tbody>
      </table></div>
    <//>
  </div>`;
}

function OrderForm({ info, quote, account, onDone }) {
  const [side, setSide] = useState('buy');
  const [type, setType] = useState('market');
  const [mode, setMode] = useState(info.kind === 'crypto' ? 'amount' : 'qty');
  const [value, setValue] = useState('');
  const [limit, setLimit] = useState('');
  const [busy, setBusy] = useState(false);
  const held = account ? account.positions.find((p) => p.symbol === info.symbol) : null;
  const freeQty = held ? Math.max(held.qty - held.bot_qty, 0) : 0;
  const submit = async () => {
    const v = parseFloat(value);
    if (!(v > 0)) { toast('수량 또는 금액을 입력하세요', 'error'); return; }
    const body = { broker: info.broker, symbol: info.symbol, side, type };
    if (side === 'buy' && mode === 'amount') body.amount = v; else body.qty = v;
    if (type === 'limit') {
      const p = parseFloat(limit);
      if (!(p > 0)) { toast('지정가를 입력하세요', 'error'); return; }
      body.price = p;
    }
    setBusy(true);
    try {
      const o = await post('/orders', body);
      toast(o.status === 'filled' ? `${side === 'buy' ? '매수' : '매도'} 체결: ${qty(o.filled_qty)} @ ${price(o.avg_fill_price)}` : '지정가 주문을 접수했습니다');
      setValue('');
      onDone && onDone();
    } catch (e) { toastError(e); }
    setBusy(false);
  };
  const byAmount = side === 'buy' && mode === 'amount';
  return html`<${Card} title="수동 주문" sub="가상 계좌로 체결됩니다">
    <div class="stack">
      <div class="row wrap">
        <${Seg} label="매수/매도" value=${side} onChange=${setSide} options=${[['buy', '매수'], ['sell', '매도']]} />
        <${Seg} label="주문 유형" value=${type} onChange=${setType} options=${[['market', '시장가'], ['limit', '지정가']]} />
      </div>
      ${type === 'limit' ? html`<${Field} label="지정가 (원)"><input class="input num" inputmode="decimal" placeholder=${price(quote.price)} value=${limit} onInput=${(e) => setLimit(e.target.value)} /><//>` : null}
      <${Field} label=${byAmount ? '주문 금액 (원)' : '주문 수량'}
        hint=${side === 'buy' ? `미배분 현금 ${won(account ? Math.max(account.unallocated_cash, 0) : 0)}` : `수동 매도 가능 ${qty(freeQty)}`}>
        <div class="row">
          <input class="input num grow" inputmode="decimal" value=${value} onInput=${(e) => setValue(e.target.value)} />
          ${side === 'buy' ? html`<${Seg} label="입력 기준" value=${mode} onChange=${(m) => { setMode(m); setValue(''); }} options=${[['qty', '수량'], ['amount', '금액']]} />` : null}
        </div>
      <//>
      <button class=${`btn block ${side === 'buy' ? 'buy' : 'sell'}`} disabled=${busy} onClick=${submit}>${side === 'buy' ? '매수' : '매도'} 주문</button>
      ${!quote.is_open ? html`<div class="hint">지금은 장 운영 시간이 아니어서 주문이 거부됩니다.</div>` : null}
    </div>
  <//>`;
}

export function MarketDetail({ symbol }) {
  const { meta, summary, reloadSummary } = useContext(AppContext);
  const info = meta.symbols.find((s) => s.symbol === symbol);
  const [tf, setTf] = useState('15m');
  const [strategyId, setStrategyId] = useState('');
  const strategies = useApi('/strategies');
  const candles = useApi(info ? '/candles' : null, {
    params: { symbol, tf, count: 400, strategy_id: strategyId || undefined },
    interval: 3000,
  });
  const markets = useApi('/markets', { interval: 3000 });
  useEffect(() => { document.title = info ? `${info.name} — Javis Stock` : 'Javis Stock'; return () => { document.title = 'Javis Stock'; }; }, [symbol]);
  if (!info) return html`<${Empty}>알 수 없는 종목입니다<//>`;
  const quote = markets.data ? markets.data.items.find((s) => s.symbol === symbol) : null;
  const account = summary ? summary.accounts.find((a) => a.broker === info.broker) : null;
  const usable = strategies.data ? strategies.data.items.filter((s) => s.market === 'any' || s.market === info.kind) : [];
  return html`<div class="stack">
    <div class="row between wrap" style="align-items:flex-end">
      <div>
        <div class="row"><h2 style="font-size:20px">${info.name}</h2><span class="sym-code">${info.symbol} · ${info.market === 'KRW' ? '업비트' : info.market}</span><${SimNote} /></div>
        ${quote ? html`<div class="row" style="align-items:baseline;margin-top:2px">
          <span class=${`num ${dir(quote.change)}`} style="font-size:28px;font-weight:700">${price(quote.price)}</span>
          <${Change} value=${quote.change_pct} /><span class=${`num small ${dir(quote.change)}`}>${signedWon(quote.change).replace('원', '')}</span>
        </div>` : null}
      </div>
      ${quote ? html`<dl class="kv hide-mobile" style="grid-template-columns:auto auto auto auto;gap:2px 14px">
        <dt>시가</dt><dd>${price(quote.open)}</dd><dt>고가</dt><dd>${price(quote.high)}</dd>
        <dt>전일</dt><dd>${price(quote.prev_close)}</dd><dt>저가</dt><dd>${price(quote.low)}</dd>
      </dl>` : null}
    </div>
    <div class="grid side">
      <${Card} flush>
        <div class="row between wrap" style="padding:12px 12px 8px">
          <${Seg} label="봉 단위" value=${tf} onChange=${setTf} options=${['1m', '5m', '15m', '1h', '4h', '1d'].map((t) => [t, TF_LABEL[t]])} />
          <select class="input sm" style="width:auto;max-width:220px" aria-label="전략 겹쳐 보기" value=${strategyId} onChange=${(e) => setStrategyId(e.target.value)}>
            <option value="">전략 겹쳐 보기 (없음)</option>
            ${usable.map((s) => html`<option key=${s.id} value=${s.id}>${s.name}</option>`)}
          </select>
        </div>
        ${candles.error && !candles.data ? html`<div style="padding:12px"><${ErrorBox} error=${candles.error} /></div>` : null}
        ${candles.data
          ? html`<${PriceChart} candles=${candles.data.candles} indicators=${candles.data.indicators} signals=${candles.data.signals} height=${380} />`
          : html`<${Loading} />`}
        ${strategyId ? html`<div class="hint" style="padding:8px 12px">▲ 진입 신호 · ▼ 청산 신호 (봉 마감 기준, 실제 체결은 다음 봉 시가)</div>` : null}
      <//>
      ${quote ? html`<${OrderForm} info=${info} quote=${quote} account=${account} onDone=${reloadSummary} />` : null}
    </div>
  </div>`;
}
