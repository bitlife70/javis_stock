// 대시보드: 자산 현황, 평가금액 추이, 계좌, 봇, 최근 체결
import { html, useState, useContext } from '../../vendor/preact-htm.js';
import { post } from '../api.js';
import { AppContext, Card, Seg, Pnl, PnlStat, Stat, Empty, Icon, useApi, toastError, SimNote } from '../ui.js';
import { LineChart } from '../charts.js';
import { won, qty, price, dateTime, BROKER_LABEL, TF_LABEL } from '../format.js';

function AccountCard({ acc }) {
  return html`<${Card} flush>
    <div style="padding:14px 16px 10px">
      <div class="row between">
        <div class="row"><b>${acc.name}</b><span class="badge">가상 연결</span></div>
        <span class=${`badge ${acc.market_open ? 'good' : ''}`}><span class="dot"></span>${acc.kind === 'crypto' ? '24시간 거래' : acc.market_open ? '장중' : '장 마감'}</span>
      </div>
      <div class="row between" style="margin-top:8px;align-items:flex-end">
        <div><div class="stat-label">평가금액</div><div class="stat-value">${won(acc.equity)}</div></div>
        <div class="right"><div class="stat-label">오늘</div><${Pnl} value=${acc.day_pnl} percent=${acc.day_pnl_pct} /></div>
      </div>
      <dl class="kv" style="margin:10px 0 0">
        <dt>예수금</dt><dd>${won(acc.cash)}</dd>
        <dt>봇 미배분 현금</dt><dd>${won(Math.max(acc.unallocated_cash, 0))}</dd>
        <dt>누적 손익</dt><dd><${Pnl} value=${acc.pnl} percent=${acc.pnl_pct} /></dd>
      </dl>
    </div>
    ${acc.positions.length ? html`<div class="table-wrap"><table class="tbl">
      <thead><tr><th>보유 종목</th><th class="right">수량</th><th class="right">평가금액</th><th class="right">손익</th></tr></thead>
      <tbody>${acc.positions.map((p) => html`<tr key=${p.symbol} class="click" onClick=${() => { location.hash = `/market/${encodeURIComponent(p.symbol)}`; }}>
        <td><div class="sym-name">${p.name}</div><div class="sym-code">평단 ${price(p.avg_price)}</div></td>
        <td class="right num">${qty(p.qty)}</td>
        <td class="right num">${won(p.value)}</td>
        <td class="right"><${Pnl} percent=${p.pnl_pct} /></td>
      </tr>`)}</tbody></table></div>` : html`<div class="empty" style="padding:16px">보유 종목 없음</div>`}
  <//>`;
}

export function BotRow({ bot, onChange }) {
  const act = async (e, action) => {
    e.preventDefault(); e.stopPropagation();
    try { await post(`/bots/${bot.id}/${action}`); onChange && onChange(); } catch (err) { toastError(err); }
  };
  const running = bot.status === 'running';
  return html`<a class="list-item" href=${`#/bots/${bot.id}`}>
    <span class=${`pulse ${running ? '' : 'off'}`} aria-label=${running ? '실행 중' : '정지'}></span>
    <div class="grow">
      <div class="sym-name ellipsis">${bot.name}</div>
      <div class="sym-code ellipsis">${BROKER_LABEL[bot.broker]} · ${TF_LABEL[bot.timeframe] || bot.timeframe} · ${bot.symbols.length}종목 · 보유 ${bot.positions.length}</div>
    </div>
    <div class="right">
      <div class="num" style="font-weight:600">${won(bot.equity)}</div>
      <${Pnl} percent=${bot.pnl_pct} />
    </div>
    ${running
      ? html`<button class="btn sm" onClick=${(e) => act(e, 'stop')} aria-label="봇 정지"><${Icon} name="stop" /><span class="hide-mobile">정지</span></button>`
      : html`<button class="btn sm primary" onClick=${(e) => act(e, 'start')} aria-label="봇 시작"><${Icon} name="play" /><span class="hide-mobile">시작</span></button>`}
  </a>`;
}

export function TradeTable({ items, compact }) {
  if (!items || !items.length) return html`<${Empty}>체결 내역이 없습니다<//>`;
  return html`<div class="table-wrap"><table class="tbl">
    <thead><tr><th>시각</th><th>종목</th><th>구분</th><th class="right">체결가</th>${compact ? null : html`<th class="right">수량</th><th class="right">금액</th>`}<th class="right">손익</th><th>사유</th></tr></thead>
    <tbody>${items.map((t) => html`<tr key=${t.id}>
      <td class="nowrap num muted">${dateTime(t.ts)}</td>
      <td><div class="sym-name">${t.name}</div>${t.bot_name ? html`<div class="sym-code">${t.bot_name}</div>` : null}</td>
      <td class="nowrap"><b class=${t.side === 'buy' ? 'up' : 'down'}>${t.side === 'buy' ? '매수' : '매도'}</b></td>
      <td class="right num">${price(t.price)}</td>
      ${compact ? null : html`<td class="right num">${qty(t.qty)}</td><td class="right num">${won(t.amount)}</td>`}
      <td class="right">${t.pnl === null || t.pnl === undefined ? html`<span class="faint">-</span>` : html`<${Pnl} value=${compact ? undefined : t.pnl} percent=${t.pnl_pct} />`}</td>
      <td class="muted nowrap">${t.reason_label}</td>
    </tr>`)}</tbody>
  </table></div>`;
}

export function Dashboard() {
  const { summary, reloadSummary } = useContext(AppContext);
  const [scope, setScope] = useState('total');
  const equity = useApi('/equity', { params: { scope, points: 300 }, interval: 10000 });
  const trades = useApi('/trades', { params: { limit: 8 }, events: ['trade'] });
  const logs = useApi('/logs', { params: { limit: 8 }, interval: 5000 });
  if (!summary) return html`<div class="boot">불러오는 중…</div>`;
  const t = summary.total;
  const running = summary.bots.filter((b) => b.status === 'running').length;
  const holding = summary.accounts.reduce((n, a) => n + a.positions.length, 0);
  const series = equity.data ? equity.data.series : [];
  return html`<div class="stack" style="gap:14px">
    <${Card}>
      <div class="hero-row">
        <div>
          <div class="row"><span class="stat-label">총 평가금액</span><${SimNote} /></div>
          <div class="hero">${won(t.equity, { unit: false })}<span class="unit">원</span></div>
        </div>
        <div class="stats">
          <${PnlStat} label="오늘 손익" value=${t.day_pnl} percent=${t.day_pnl_pct} />
          <${PnlStat} label="누적 손익" value=${t.pnl} percent=${t.pnl_pct} />
          <${Stat} label="실행 중인 봇" sub=${`전체 ${summary.bots.length}개`}>${running}개<//>
          <${Stat} label="보유 종목">${holding}개<//>
        </div>
      </div>
    <//>

    <${Card} title="평가금액 추이" action=${html`<${Seg} label="계좌 선택" value=${scope} onChange=${setScope}
        options=${[['total', '전체'], ['kis', '한국투자증권'], ['upbit', '업비트']]} />`}>
      ${series.length > 1
        ? html`<${LineChart} height=${240} series=${[{ name: '평가금액', data: series, area: true }]} />`
        : html`<${Empty}>기록이 쌓이면 추이가 표시됩니다 (가상 시각 기준 10분 간격)<//>`}
    <//>

    <div class="grid cols-2">${summary.accounts.map((a) => html`<${AccountCard} key=${a.broker} acc=${a} />`)}</div>

    <${Card} flush title="자동매매 봇" action=${html`<a class="btn sm" href="#/bots?new=1"><${Icon} name="plus" />봇 만들기</a>`}>
      ${summary.bots.length
        ? html`<div class="list">${summary.bots.map((b) => html`<${BotRow} key=${b.id} bot=${b} onChange=${reloadSummary} />`)}</div>`
        : html`<div class="empty">
            <p>아직 봇이 없습니다. 전략을 골라 가상 계좌로 자동매매를 시작해 보세요.</p>
            <div class="row wrap" style="justify-content:center;margin-top:12px">
              <a class="btn primary" href="#/strategies">전략 라이브러리</a>
              <a class="btn" href="#/strategies/explore">전략 탐색</a>
              <a class="btn" href="#/strategies/ai"><${Icon} name="spark" />Claude로 전략 만들기</a>
            </div>
          </div>`}
    <//>

    <div class="grid cols-2">
      <${Card} flush title="최근 체결" action=${html`<a class="btn ghost sm" href="#/history">전체 보기</a>`}>
        <${TradeTable} items=${trades.data ? trades.data.items : []} compact />
      <//>
      <${Card} flush title="엔진 로그" action=${html`<a class="btn ghost sm" href="#/history/logs">전체 보기</a>`}>
        ${logs.data && logs.data.items.length
          ? html`<div class="list">${logs.data.items.map((l) => html`<div key=${l.id} class="list-item" style="padding:9px 16px;align-items:flex-start">
              <span class="num faint small nowrap" style="padding-top:1px">${dateTime(l.ts)}</span>
              <span class="small grow" style=${l.level === 'warn' ? 'color:var(--warning)' : l.level === 'error' ? 'color:var(--critical)' : ''}>${l.message}</span>
            </div>`)}</div>`
          : html`<${Empty}>로그가 없습니다<//>`}
      <//>
    </div>
  </div>`;
}
