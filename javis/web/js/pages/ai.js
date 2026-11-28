// Claude(구독 계정)로 전략 만들기
import { html, useState, useEffect, useRef, useContext } from '../../vendor/preact-htm.js';
import { get, post, pollJob } from '../api.js';
import { AppContext, Card, Seg, Field, Banner, Empty, Icon, CondTree, useApi, toast, toastError } from '../ui.js';
import { MetricsGrid, EquityChart, StrategyBadges, SimWarning } from './strategies.js';
import { TF_LABEL, dateTime } from '../format.js';

const EXAMPLES = [
  'RSI와 볼린저 밴드, 거래량을 조합한 단기 반등 전략',
  '이동평균 정배열과 MACD로 추세를 확인하고 눌림목에서 사는 스윙 전략',
  '변동성이 줄어든 뒤 거래량과 함께 박스권을 돌파할 때 따라붙는 전략',
  '하락장에서는 쉬고 상승 추세에서만 매매하는 보수적인 일봉 전략',
];

function ResultCard({ item, onSaved }) {
  const [saved, setSaved] = useState(false);
  const [showJson, setShowJson] = useState(false);
  const v = item.view;
  const save = async () => {
    try { const s = await post('/strategies', item.strategy); setSaved(true); toast(`'${s.name}' 전략을 라이브러리에 저장했습니다`); onSaved && onSaved(s); } catch (e) { toastError(e); }
  };
  return html`<${Card}>
    <div class="stack">
      <div class="row between wrap" style="align-items:flex-start">
        <div class="grow" style="min-width:220px">
          <b style="font-size:16px">${v.name}</b>
          <div class="row wrap" style="margin:6px 0"><${StrategyBadges} s=${v} />${v.tags.map((t) => html`<span key=${t} class="tag">${t}</span>`)}</div>
          <p class="muted">${v.description}</p>
        </div>
        <div class="row">
          <button class="btn ghost sm" onClick=${() => setShowJson(!showJson)}>${showJson ? '규칙 보기' : 'JSON'}</button>
          ${saved ? html`<a class="btn sm" href=${`#/strategies/s/${v.id}`}><${Icon} name="check" />저장됨 · 열기</a>`
            : html`<button class="btn primary sm" onClick=${save}>라이브러리에 저장</button>`}
        </div>
      </div>
      ${showJson ? html`<pre class="json">${JSON.stringify(item.strategy, null, 2)}</pre>` : html`<div class="grid cols-2">
        <div><div class="label" style="margin-bottom:6px">진입 (매수)</div><${CondTree} node=${v.entry} /></div>
        <div><div class="label" style="margin-bottom:6px">청산 (매도)</div><${CondTree} node=${v.exit} />
          <div class="chips" style="margin-top:8px">${v.risk.map((r) => html`<span key=${r} class="tag">${r}</span>`)}</div></div>
      </div>`}
      ${item.backtest ? html`<div class="divider" style="margin:0"></div>
        <div class="label">자동 백테스트 (${item.backtest.meta.market === 'stock' ? '주식' : '가상자산'} ${item.backtest.meta.symbols.length}종목, ${TF_LABEL[item.backtest.meta.timeframe]})</div>
        <${MetricsGrid} m=${item.backtest.metrics} />
        <${EquityChart} result=${item.backtest} height=${180} />` : null}
      ${item.backtest_error ? html`<div class="hint">백테스트 실패: ${item.backtest_error}</div>` : null}
    </div>
  <//>`;
}

export function AiTab({ base }) {
  const { meta } = useContext(AppContext);
  const status = useApi('/ai/status');
  const history = useApi('/ai/jobs');
  const baseStrategy = useApi(base ? `/strategies/${base}` : null);
  const [request, setRequest] = useState('');
  const [market, setMarket] = useState('any');
  const [timeframe, setTimeframe] = useState('');
  const [count, setCount] = useState(1);
  const [job, setJob] = useState(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => {
    if (baseStrategy.data) {
      setMarket(baseStrategy.data.market);
      setTimeframe(baseStrategy.data.timeframe);
      setRequest((r) => r || '백테스트 결과를 보고 약점을 보완해 주세요. 신호 빈도와 손절 규칙을 다시 검토해 주세요.');
    }
  }, [baseStrategy.data]);

  // 화면에 보여 줄 작업 id. 늦게 도착한 다른 작업의 응답이 현재 화면을 덮어쓰지 않게 한다.
  const active = useRef(null);
  const show = (id) => (j) => { if (alive.current && active.current === id) setJob(j); };
  const watch = (id) => { active.current = id; return pollJob(id, show(id), 1200).then(() => history.reload()).catch(toastError); };
  useEffect(() => {
    if (active.current || !history.data || !history.data.items.length) return;
    const latest = history.data.items[0];
    if (['queued', 'running'].includes(latest.status)) watch(latest.id);
  }, [history.data]);

  const run = async () => {
    if (request.trim().length < 2) { toast('어떤 전략을 원하는지 적어 주세요', 'error'); return; }
    try {
      const j = await post('/ai/generate', { request, market, timeframe: timeframe || null, count, base_strategy_id: base || null });
      active.current = j.id;
      setJob(j);
      watch(j.id);
    } catch (e) { toastError(e); }
  };
  const openJob = async (id) => { try { active.current = id; setJob(await get(`/jobs/${id}`)); window.scrollTo(0, 0); } catch (e) { toastError(e); } };

  const st = status.data;
  const ready = st && st.installed && st.logged_in;
  const running = job && ['queued', 'running'].includes(job.status);
  const result = job && job.status === 'done' ? job.result : null;
  return html`<div class="stack">
    ${st && !ready ? html`<${Banner} kind="warning" action=${html`<button class="btn sm" onClick=${status.reload}>다시 확인</button>`}>
      <b>Claude 연결이 필요합니다.</b> ${st.message}<//>` : null}
    <${Card} title=${base ? 'Claude로 전략 개선' : 'Claude로 전략 만들기'}
      sub="구독 계정으로 로그인한 Claude Code를 통해 전략을 설계합니다 (API 키 과금 없음)"
      action=${st ? html`<span class=${`badge ${ready ? 'good' : 'warning'}`}><span class="dot"></span>${ready ? 'Claude 연결됨' : st.installed ? '로그인 필요' : '미설치'}</span>` : null}>
      <div class="stack">
        ${baseStrategy.data ? html`<div class="banner info"><${Icon} name="info" /><span>기준 전략: <b>${baseStrategy.data.name}</b> — 현재 규칙과 백테스트 결과를 Claude에게 함께 전달합니다.</span></div>` : null}
        <${Field} label="어떤 전략을 원하나요?">
          <textarea class="input" rows="3" placeholder="예: RSI와 볼린저 밴드, 거래량을 조합한 단기 반등 전략" value=${request} onInput=${(e) => setRequest(e.target.value)} maxlength="2000"></textarea>
        <//>
        ${base ? null : html`<div class="chips">${EXAMPLES.map((ex) => html`<span key=${ex} class="chip" role="button" tabindex="0" onClick=${() => setRequest(ex)}>${ex}</span>`)}</div>`}
        <div class="row wrap" style="align-items:flex-end">
          <${Field} label="시장"><${Seg} label="시장" value=${market} onChange=${setMarket} options=${[['any', '공용'], ['stock', '주식'], ['crypto', '가상자산']]} /><//>
          <${Field} label="봉 단위">
            <select class="input" style="width:auto" value=${timeframe} onChange=${(e) => setTimeframe(e.target.value)}>
              <option value="">Claude가 선택</option>
              ${meta.timeframes.map((t) => html`<option key=${t} value=${t}>${TF_LABEL[t] || t}</option>`)}
            </select>
          <//>
          ${base ? null : html`<${Field} label="전략 수"><${Seg} label="전략 수" value=${count} onChange=${setCount} options=${[[1, '1개'], [2, '2개'], [3, '3개']]} /><//>`}
          <button class="btn primary" disabled=${running || !ready} onClick=${run}><${Icon} name="spark" />${base ? '개선안 만들기' : '전략 만들기'}</button>
        </div>
      </div>
    <//>

    ${running ? html`<${Card}><div class="row"><div class="spinner"></div><b>${job.message || 'Claude 호출 중…'}</b></div>
      <div class="hint" style="margin-top:6px">보통 10초~1분 정도 걸립니다. 받은 전략은 자동으로 검증·백테스트합니다.</div><//>` : null}
    ${job && job.status === 'error' ? html`<${Banner} kind="critical">전략 생성 실패: ${job.error}<//>` : null}

    ${result ? html`
      ${result.notes ? html`<${Card} title="Claude의 설계 메모"><p style="white-space:pre-line">${result.notes}</p>
        <div class="hint" style="margin-top:8px">${result.usage.models.join(', ')} · ${(result.usage.duration_ms / 1000).toFixed(0)}초 · 호출 ${result.usage.calls}회</div><//>` : null}
      ${result.strategies.length ? html`<${SimWarning} />` : null}
      ${result.strategies.map((item) => html`<${ResultCard} key=${item.strategy.id} item=${item} />`)}
      ${result.problems.map((p) => html`<${Banner} key=${p.id} kind="warning">검증에 실패해 제외한 전략 ${p.id || ''}: ${p.errors.slice(0, 3).join(' / ')}<//>`)}
      ${!result.strategies.length && !result.problems.length ? html`<${Empty}>생성된 전략이 없습니다<//>` : null}
    ` : null}

    ${history.data && history.data.items.length ? html`<${Card} flush title="이전 요청">
      <div class="list">${history.data.items.map((j) => html`<div key=${j.id} class="list-item click" onClick=${() => openJob(j.id)}>
        <span class=${`badge ${j.status === 'done' ? 'good' : j.status === 'error' ? 'critical' : ''}`}>${{ done: '완료', error: '실패', running: '진행 중', queued: '대기', cancelled: '취소' }[j.status]}</span>
        <span class="grow ellipsis">${j.request.request}</span>
        <span class="small faint nowrap">${dateTime(Math.floor(j.created))}</span>
      </div>`)}</div>
    <//>` : null}
  </div>`;
}
