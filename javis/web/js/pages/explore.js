// 전략 탐색: 여러 전략 × 파라미터 조합을 백테스트해 순위를 매기고 바로 적용
import { html, useState, useContext, useEffect, useRef } from '../../vendor/preact-htm.js';
import { get, post, pollJob } from '../api.js';
import { AppContext, Card, Seg, Field, MultiSelect, Pnl, Empty, Loading, Sparkline, Icon, useApi, toast, toastError } from '../ui.js';
import { BotDialog } from './bots.js';
import { SimWarning } from './strategies.js';
import { pct, num, dateTime, TF_LABEL } from '../format.js';

export function ExploreTab() {
  const { meta } = useContext(AppContext);
  const strategies = useApi('/strategies');
  const history = useApi('/explore');
  const [market, setMarket] = useState('stock');
  const [picked, setPicked] = useState(null);
  const [symbols, setSymbols] = useState(null);
  const [trials, setTrials] = useState(20);
  const [objective, setObjective] = useState('sharpe');
  const [job, setJob] = useState(null);
  const [apply, setApply] = useState(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  const usable = strategies.data ? strategies.data.items.filter((s) => s.market === 'any' || s.market === market) : [];
  const marketSymbols = meta.symbols.filter((s) => s.kind === market);
  useEffect(() => { setPicked(null); setSymbols(null); }, [market]);
  const pickedIds = picked || usable.map((s) => s.id);
  const symbolIds = symbols || marketSymbols.map((s) => s.symbol);

  // 화면에 보여 줄 작업 id. 늦게 도착한 다른 작업의 응답이 현재 화면을 덮어쓰지 않게 한다.
  const active = useRef(null);
  const show = (id) => (j) => { if (alive.current && active.current === id) setJob(j); };
  const watch = (id) => { active.current = id; return pollJob(id, show(id), 700).then(() => history.reload()).catch(toastError); };
  // 진행 중이던 탐색은 이어서, 끝난 탐색은 마지막 결과를 보여 준다
  useEffect(() => {
    if (active.current || !history.data || !history.data.items.length) return;
    const latest = history.data.items[0];
    if (['queued', 'running'].includes(latest.status)) { watch(latest.id); return; }
    active.current = latest.id;
    get(`/jobs/${latest.id}`).then(show(latest.id)).catch(() => {});
  }, [history.data]);

  const run = async () => {
    if (!pickedIds.length || !symbolIds.length) { toast('전략과 종목을 하나 이상 선택하세요', 'error'); return; }
    try {
      const j = await post('/explore', { market, strategy_ids: pickedIds, symbols: symbolIds, trials, objective });
      active.current = j.id;
      setJob(j);
      watch(j.id);
    } catch (e) { toastError(e); }
  };
  const saveParams = async (row) => {
    try {
      const full = await get(`/strategies/${row.strategy_id}`);
      const spec = JSON.parse(JSON.stringify(full.spec));
      Object.entries(row.params).forEach(([k, v]) => { if (spec.params[k]) spec.params[k].default = v; });
      const stamp = new Date().toISOString().slice(5, 10).replace('-', '');
      spec.id = `${row.strategy_id.slice(0, 38)}_opt${stamp}`;
      spec.name = `${full.name} (탐색 ${stamp})`;
      spec.author = 'user';
      const saved = await post('/strategies', { ...spec, overwrite: true });
      toast(`'${saved.name}' 전략으로 저장했습니다`);
      strategies.reload();
    } catch (e) { toastError(e); }
  };

  const running = job && ['queued', 'running'].includes(job.status);
  const rows = job && job.result ? job.result.rows : null;
  return html`<div class="stack">
    <${Card} title="탐색 조건" sub="기간을 학습/검증 구간으로 나눠 과최적화를 걸러 냅니다">
      <div class="stack">
        <div class="row wrap">
          <${Seg} label="시장" value=${market} onChange=${setMarket} options=${[['stock', '주식'], ['crypto', '가상자산']]} />
          <${Seg} label="평가 기준" value=${objective} onChange=${setObjective} options=${Object.entries(meta.objectives)} />
        </div>
        <${Field} label=${`대상 전략 (${pickedIds.length}개)`}>
          ${strategies.data ? html`<${MultiSelect} value=${pickedIds} onChange=${setPicked} options=${usable.map((s) => [s.id, s.name])} />` : html`<${Loading} />`}
        <//>
        <${Field} label=${`대상 종목 (${symbolIds.length}개)`}>
          <${MultiSelect} value=${symbolIds} onChange=${setSymbols} options=${marketSymbols.map((s) => [s.symbol, s.name])} />
        <//>
        <div class="row wrap" style="align-items:flex-end">
          <${Field} label="전략당 파라미터 조합 수">
            <${Seg} label="조합 수" value=${trials} onChange=${setTrials} options=${[[10, '10'], [20, '20'], [40, '40'], [80, '80']]} />
          <//>
          <button class="btn primary" disabled=${running} onClick=${run}><${Icon} name="search" />탐색 시작</button>
        </div>
      </div>
    <//>

    ${running ? html`<${Card}>
      <div class="row between"><b>탐색 중…</b><span class="num muted">${Math.round(job.progress * 100)}%</span></div>
      <div class="progress" style="margin:10px 0 6px"><div style=${`width:${Math.round(job.progress * 100)}%`}></div></div>
      <div class="row between"><span class="small muted">${job.message}</span>
        <button class="btn ghost sm" onClick=${() => post(`/jobs/${job.id}/cancel`).catch(toastError)}>중단</button></div>
    <//>` : null}
    ${job && job.status === 'error' ? html`<div class="banner critical"><${Icon} name="alert" />탐색 실패: ${job.error}</div>` : null}

    ${rows ? html`
      <${SimWarning} />
      <${Card} flush title="탐색 결과" sub=${`${job.result.market === 'stock' ? '주식' : '가상자산'} ${job.result.symbols.length}종목 · ${meta.objectives[job.result.objective]} 기준 · ${dateTime(Math.floor(job.updated))}`}>
        ${rows.length ? html`<div class="table-wrap"><table class="tbl">
          <thead><tr><th>#</th><th>전략</th><th class="right">점수</th><th class="right">학습 구간</th><th class="right">검증 구간</th><th class="right">전체 수익률</th><th class="right">MDD</th><th class="right">거래</th><th>추이</th><th></th></tr></thead>
          <tbody>${rows.map((r) => (r.error ? html`<tr key=${r.strategy_id}><td>-</td><td>${r.name}</td><td colspan="8" class="muted">${r.error}</td></tr>` : html`<tr key=${r.strategy_id}>
            <td class="num muted">${r.rank}</td>
            <td style="min-width:180px">
              <a class="sym-name" href=${`#/strategies/s/${r.strategy_id}`} style="text-decoration:underline">${r.name}</a>
              <div class="sym-code">${TF_LABEL[r.timeframe] || r.timeframe} · ${Object.entries(r.params).map(([k, v]) => `${k}=${v}`).join(', ') || '파라미터 없음'}</div>
              ${r.overfit ? html`<span class="badge warning" title="학습 구간에서만 성과가 좋고 검증 구간에서 무너졌습니다"><${Icon} name="alert" />과최적화 의심</span>` : null}
            </td>
            <td class="right num" style="font-weight:600">${r.score <= -90 ? html`<span class="faint">거래 없음</span>` : num(r.score)}</td>
            <td class="right"><${Pnl} percent=${r.in_sample.total_return_pct} /><div class="small faint num">${r.score_is <= -90 ? '거래 없음' : `점수 ${num(r.score_is)}`}</div></td>
            <td class="right"><${Pnl} percent=${r.out_of_sample.total_return_pct} /><div class="small faint num">${r.score_oos <= -90 ? '거래 없음' : `점수 ${num(r.score_oos)}`}</div></td>
            <td class="right"><${Pnl} percent=${r.full.total_return_pct} /></td>
            <td class="right num">-${num(r.full.mdd_pct, 1)}%</td>
            <td class="right num">${r.full.n_trades}</td>
            <td><${Sparkline} series=${r.equity} /></td>
            <td class="nowrap">
              <button class="btn sm primary" onClick=${() => setApply(r)}>적용</button>
              ${r.is_default ? null : html` <button class="btn sm" title="이 파라미터를 기본값으로 한 내 전략으로 저장" onClick=${() => saveParams(r)}>저장</button>`}
            </td>
          </tr>`))}</tbody>
        </table></div>` : html`<${Empty}>결과가 없습니다<//>`}
      <//>
      <p class="hint">점수 = (학습 구간 점수 + 검증 구간 점수) ÷ 2. 파라미터는 학습 구간 성과만 보고 고른 뒤 검증 구간에서 다시 평가합니다. "적용"을 누르면 해당 파라미터로 봇을 만듭니다.</p>
    ` : (!running && !job ? html`<${Empty}>조건을 정하고 "탐색 시작"을 누르면 전략별 최적 파라미터와 순위를 계산합니다.<//>` : null)}

    ${apply ? html`<${BotDialog} preset=${{ strategyId: apply.strategy_id, params: apply.params, symbols: job.result.symbols, timeframe: apply.timeframe }}
      onClose=${() => setApply(null)} onCreated=${(b) => { location.hash = `/bots/${b.id}`; }} />` : null}
  </div>`;
}
