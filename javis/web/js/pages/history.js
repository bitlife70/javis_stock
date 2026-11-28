// 거래 내역: 체결, 미체결 주문, 엔진 로그
import { html, useState } from '../../vendor/preact-htm.js';
import { del } from '../api.js';
import { Card, Seg, Empty, Loading, useApi, toast, toastError, navigate } from '../ui.js';
import { TradeTable } from './dashboard.js';
import { price, qty, dateTime, BROKER_LABEL } from '../format.js';

const ORDER_STATUS = { open: '미체결', filled: '체결', cancelled: '취소', rejected: '거부' };

function Orders() {
  const [status, setStatus] = useState('open');
  const { data, reload } = useApi('/orders', { params: { status, limit: 200 }, interval: 4000 });
  const cancel = async (id) => { try { await del(`/orders/${id}`); toast('주문을 취소했습니다'); reload(); } catch (e) { toastError(e); } };
  if (!data) return html`<${Loading} />`;
  return html`<div class="stack">
    <${Seg} label="주문 상태" value=${status} onChange=${setStatus} options=${[['open', '미체결'], ['all', '전체 주문']]} />
    <${Card} flush>
      ${data.items.length ? html`<div class="table-wrap"><table class="tbl">
        <thead><tr><th>시각</th><th>계좌</th><th>종목</th><th>구분</th><th class="right">수량</th><th class="right">가격</th><th>상태</th><th></th></tr></thead>
        <tbody>${data.items.map((o) => html`<tr key=${o.id}>
          <td class="num muted nowrap">${dateTime(o.created_ts)}</td><td class="muted nowrap">${BROKER_LABEL[o.broker]}</td>
          <td class="sym-name">${o.name}</td>
          <td class="nowrap"><b class=${o.side === 'buy' ? 'up' : 'down'}>${o.side === 'buy' ? '매수' : '매도'}</b> <span class="muted">${o.type === 'limit' ? '지정가' : '시장가'}</span></td>
          <td class="right num">${qty(o.qty)}</td>
          <td class="right num">${o.status === 'filled' ? price(o.avg_fill_price) : o.price ? price(o.price) : '-'}</td>
          <td><span class=${`badge ${o.status === 'filled' ? 'good' : o.status === 'rejected' ? 'critical' : ''}`}>${ORDER_STATUS[o.status]}</span>
            ${o.message ? html`<div class="small faint">${o.message}</div>` : null}</td>
          <td>${o.status === 'open' ? html`<button class="btn sm" onClick=${() => cancel(o.id)}>취소</button>` : null}</td>
        </tr>`)}</tbody>
      </table></div>` : html`<${Empty}>${status === 'open' ? '미체결 주문이 없습니다' : '주문 내역이 없습니다'}<//>`}
    <//>
  </div>`;
}

function Trades() {
  const { data } = useApi('/trades', { params: { limit: 300 }, events: ['trade'] });
  if (!data) return html`<${Loading} />`;
  return html`<${Card} flush><${TradeTable} items=${data.items} /><//>`;
}

function Logs() {
  const [level, setLevel] = useState('');
  const { data } = useApi('/logs', { params: { limit: 300, level: level || undefined }, interval: 4000 });
  if (!data) return html`<${Loading} />`;
  return html`<div class="stack">
    <${Seg} label="로그 수준" value=${level} onChange=${setLevel} options=${[['', '전체'], ['warn', '경고'], ['error', '오류']]} />
    <${Card} flush>
      ${data.items.length ? html`<div class="list">${data.items.map((l) => html`<div key=${l.id} class="list-item" style="padding:9px 16px;align-items:flex-start">
        <span class="num faint small nowrap" style="padding-top:1px">${dateTime(l.ts)}</span>
        <span class="badge" style="flex:none">${{ engine: '엔진', order: '주문', signal: '신호', risk: '리스크', bot: '봇' }[l.source] || l.source}</span>
        <span class="small grow" style=${l.level === 'warn' ? 'color:var(--warning)' : l.level === 'error' ? 'color:var(--critical)' : ''}>${l.message}</span>
      </div>`)}</div>` : html`<${Empty}>로그가 없습니다<//>`}
    <//>
  </div>`;
}

export function HistoryPage({ tab }) {
  return html`<div class="stack">
    <${Seg} label="내역 종류" value=${tab} onChange=${(t) => navigate(t === 'trades' ? '/history' : `/history/${t}`)}
      options=${[['trades', '체결 내역'], ['orders', '주문'], ['logs', '엔진 로그']]} />
    ${tab === 'orders' ? html`<${Orders} />` : tab === 'logs' ? html`<${Logs} />` : html`<${Trades} />`}
  </div>`;
}
