// 전략 빌더: 보조지표를 골라 조건을 조합해 전략을 직접 만든다 (폼 편집 + JSON 직접 편집)
import { html, useState, useEffect, useRef, useContext } from '../../vendor/preact-htm.js';
import { get, post } from '../api.js';
import { AppContext, Card, Seg, Field, Banner, Loading, Icon, CondTree, useApi, toast, toastError, navigate } from '../ui.js';
import { MetricsGrid, EquityChart, SimWarning } from './strategies.js';
import { TF_LABEL } from '../format.js';

const PRICE_FIELDS = [['close', '종가'], ['open', '시가'], ['high', '고가'], ['low', '저가'], ['volume', '거래량'], ['bar_in_day', '당일 봉 순번']];
const OPS = [['>', '> 보다 큼'], ['>=', '≥ 이상'], ['<', '< 보다 작음'], ['<=', '≤ 이하'], ['crosses_above', '↗ 상향 돌파'], ['crosses_below', '↘ 하향 돌파'],
  ['rising', 'N봉 전보다 상승'], ['falling', 'N봉 전보다 하락'], ['==', '= 같음'], ['!=', '≠ 다름']];
const CATEGORY = { trend: '추세', momentum: '모멘텀', volatility: '변동성', volume: '거래량', price: '가격' };
const RISK_FIELDS = [
  ['position_size_pct', '종목당 투입 비중(%)'], ['max_positions', '최대 보유 종목 수'], ['stop_loss_pct', '손절(%)'], ['take_profit_pct', '익절(%)'],
  ['trailing_stop_pct', '추적 손절(%)'], ['atr_stop_mult', 'ATR 손절 배수'], ['max_holding_bars', '최대 보유 봉 수'], ['cooldown_bars', '재진입 대기 봉 수'],
];

const TEMPLATE = {
  id: 'my_strategy', name: '', description: '', author: 'user', market: 'any', timeframe: '1d', tags: [], params: {},
  indicators: [{ id: 'rsi', type: 'rsi', params: { period: 14 } }, { id: 'ma', type: 'sma', params: { period: 60 } }],
  entry: { all: [{ left: 'rsi', op: '<', right: 30 }, { left: 'close', op: '>', right: 'ma' }] },
  exit: { any: [{ left: 'rsi', op: '>', right: 65 }] },
  risk: { position_size_pct: 20, max_positions: 5, stop_loss_pct: 5 },
};

const opText = (o) => {
  if (o === undefined || o === null) return '';
  if (typeof o === 'object') return o.ref !== undefined ? (o.offset ? `${o.ref}[${o.offset}]` : o.ref) : String(o.value);
  return String(o);
};
const textOp = (t) => {
  const s = String(t).trim();
  if (s === '') return '';
  if (!Number.isNaN(Number(s))) return Number(s);
  const m = s.match(/^(.+)\[(\d+)\]$/);
  return m ? { ref: m[1], offset: Number(m[2]) } : s;
};
const numOrParam = (t) => { const s = String(t).trim(); if (s === '') return undefined; return s.startsWith('$') ? s : (Number.isNaN(Number(s)) ? s : Number(s)); };

function simpleOperand(o) {
  if (typeof o === 'number' || typeof o === 'string') return true;
  return o && typeof o === 'object' && o.ref !== undefined && Object.keys(o).every((k) => ['ref', 'offset'].includes(k));
}
function flatGroup(node) {
  if (!node) return true;
  const key = Object.keys(node)[0];
  if (Object.keys(node).length !== 1 || !['all', 'any'].includes(key) || !Array.isArray(node[key])) return false;
  return node[key].every((c) => c && c.op && typeof c.left === 'string' && !c.left.startsWith('$') && (c.right === undefined || simpleOperand(c.right)) && c.for === undefined);
}
const formable = (spec) => flatGroup(spec.entry) && flatGroup(spec.exit);

function CondEditor({ title, hint, node, onChange, refs, optional }) {
  const kind = node ? Object.keys(node)[0] : 'all';
  const rows = node ? node[kind] : [];
  const set = (k, list) => onChange(list.length || !optional ? { [k]: list } : null);
  const update = (i, patch) => set(kind, rows.map((r, j) => (j === i ? clean({ ...r, ...patch }) : r)));
  const clean = (r) => {
    const out = { left: r.left, op: r.op };
    if (['rising', 'falling'].includes(r.op)) out.bars = r.bars || 1; else out.right = r.right === undefined ? 0 : r.right;
    if (r.within > 1) out.within = r.within;
    return out;
  };
  return html`<${Card} title=${title} sub=${hint}
    action=${html`<${Seg} label="결합 방식" value=${kind} onChange=${(k) => set(k, rows)} options=${[['all', '모두 충족'], ['any', '하나라도']]} />`}>
    <div class="stack" style="gap:8px">
      ${rows.map((r, i) => html`<div key=${i} class="builder-row cond-row">
        <select class="input sm" aria-label="왼쪽 값" value=${r.left} onChange=${(e) => update(i, { left: e.target.value })}>
          ${refs.map(([v, t]) => html`<option key=${v} value=${v}>${t}</option>`)}
        </select>
        <select class="input sm" aria-label="비교" value=${r.op} onChange=${(e) => update(i, { op: e.target.value })}>
          ${OPS.map(([v, t]) => html`<option key=${v} value=${v}>${t}</option>`)}
        </select>
        ${['rising', 'falling'].includes(r.op)
          ? html`<input class="input sm num" type="number" min="1" aria-label="비교할 봉 수" value=${r.bars || 1} onInput=${(e) => update(i, { bars: parseInt(e.target.value, 10) || 1 })} />`
          : html`<input class="input sm" aria-label="오른쪽 값" list="builder-refs" placeholder="숫자, 지표, $파라미터" value=${opText(r.right)} onChange=${(e) => update(i, { right: textOp(e.target.value) })} />`}
        <input class="input sm num" type="number" min="1" title="최근 N봉 이내에 참이면 인정" aria-label="최근 N봉 이내" placeholder="N봉 내" value=${r.within || ''} onInput=${(e) => update(i, { within: parseInt(e.target.value, 10) || undefined })} />
        <button class="x-btn" aria-label="조건 삭제" onClick=${() => set(kind, rows.filter((_, j) => j !== i))}>×</button>
      </div>`)}
      <div><button class="btn sm" onClick=${() => set(kind, [...rows, { left: 'close', op: '>', right: refs.length > PRICE_FIELDS.length ? refs[PRICE_FIELDS.length][0] : 0 }])}><${Icon} name="plus" />조건 추가</button></div>
    </div>
  <//>`;
}

export function StrategyBuilder({ from }) {
  const { meta } = useContext(AppContext);
  const catalog = useApi('/indicators');
  const [spec, setSpec] = useState(null);
  const [editing, setEditing] = useState(false); // 내 전략을 덮어쓰는 편집인가
  const [mode, setMode] = useState('form');
  const [json, setJson] = useState('');
  const [check, setCheck] = useState(null);
  const [bt, setBt] = useState(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);

  useEffect(() => {
    if (!from) { setSpec(JSON.parse(JSON.stringify(TEMPLATE))); return; }
    get(`/strategies/${from}`).then((full) => {
      const s = JSON.parse(JSON.stringify(full.spec));
      if (full.source === 'user') setEditing(true);
      else { s.id = `${s.id.slice(0, 42)}_copy`; s.name = `${s.name} (복제)`; s.author = 'user'; }
      setSpec(s);
      if (!formable(s)) { setMode('json'); setJson(JSON.stringify(s, null, 2)); }
    }).catch(toastError);
  }, [from]);

  // 편집할 때마다 서버 검증 (잠깐 멈추면 실행)
  useEffect(() => {
    if (!spec) return undefined;
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      try { setCheck({ ok: true, view: await post('/strategies/validate', spec) }); } catch (e) { setCheck({ ok: false, errors: e.errors && e.errors.length ? e.errors : [e.message] }); }
    }, 600);
    return () => clearTimeout(timer.current);
  }, [spec]);

  if (!spec || !catalog.data) return html`<${Loading} />`;
  const inds = catalog.data.items;
  const metaOf = (type) => inds.find((x) => x.key === type);
  const up = (patch) => setSpec({ ...spec, ...patch });
  const refs = [...PRICE_FIELDS];
  spec.indicators.forEach((ind) => {
    const m = metaOf(ind.type);
    if (!m) return;
    if (m.outputs.length === 1) refs.push([ind.id, `${ind.id} (${m.label})`]);
    else m.outputs.forEach((o) => refs.push([`${ind.id}.${o}`, `${ind.id}.${o} (${m.label})`]));
  });

  const switchMode = (m) => {
    if (m === 'json') { setJson(JSON.stringify(spec, null, 2)); setMode('json'); return; }
    try {
      const parsed = JSON.parse(json);
      if (!formable(parsed)) { toast('중첩 조건이나 배수(mul/add)를 쓰는 전략은 JSON으로만 편집할 수 있습니다', 'error'); return; }
      setSpec(parsed); setMode('form');
    } catch (e) { toast(`JSON 형식 오류: ${e.message}`, 'error'); }
  };
  const onJson = (text) => { setJson(text); try { setSpec(JSON.parse(text)); } catch (e) { setCheck({ ok: false, errors: [`JSON 형식 오류: ${e.message}`] }); } };

  const addIndicator = () => {
    const m = inds[0];
    let id = m.key, n = 2;
    while (spec.indicators.some((i) => i.id === id)) id = `${m.key}${n++}`;
    up({ indicators: [...spec.indicators, { id, type: m.key, params: Object.fromEntries(m.params.map((p) => [p.name, p.default])) }] });
  };
  const setIndicator = (i, patch) => up({ indicators: spec.indicators.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const changeType = (i, type) => {
    const m = metaOf(type);
    let id = type, n = 2;
    while (spec.indicators.some((x, j) => j !== i && x.id === id)) id = `${type}${n++}`;
    setIndicator(i, { type, id, params: Object.fromEntries(m.params.map((p) => [p.name, p.default])) });
  };
  const setRisk = (k, text) => { const risk = { ...spec.risk }; const v = numOrParam(text); if (v === undefined) delete risk[k]; else risk[k] = v; up({ risk }); };
  const setParam = (name, patch) => up({ params: { ...spec.params, [name]: { ...spec.params[name], ...patch } } });
  const renameParam = (oldName, newName) => { const params = {}; Object.entries(spec.params).forEach(([k, v]) => { params[k === oldName ? newName : k] = v; }); up({ params }); };
  const addParam = () => { let n = 1; while (spec.params[`p${n}`]) n++; up({ params: { ...spec.params, [`p${n}`]: { default: 14, min: 5, max: 30, step: 5, type: 'int', desc: '' } } }); };

  const backtest = async () => {
    setBusy(true);
    try { setBt(await post('/backtest', { strategy: spec })); } catch (e) { toastError(e); }
    setBusy(false);
  };
  const save = async () => {
    setBusy(true);
    try { const s = await post('/strategies', { ...spec, overwrite: editing }); toast('전략을 저장했습니다'); navigate(`/strategies/s/${s.id}`); } catch (e) { toastError(e); }
    setBusy(false);
  };

  return html`<div class="stack">
    <datalist id="builder-refs">${refs.map(([v]) => html`<option key=${v} value=${v} />`)}${Object.keys(spec.params || {}).map((k) => html`<option key=${k} value=${`$${k}`} />`)}</datalist>
    <div class="row between wrap">
      <${Seg} label="편집 방식" value=${mode} onChange=${switchMode} options=${[['form', '폼으로 편집'], ['json', 'JSON 직접 편집']]} />
      <div class="row">
        <button class="btn" disabled=${busy || !(check && check.ok)} onClick=${backtest}>백테스트</button>
        <button class="btn primary" disabled=${busy || !(check && check.ok)} onClick=${save}>${editing ? '저장' : '새 전략으로 저장'}</button>
      </div>
    </div>

    ${check && !check.ok ? html`<${Banner} kind="critical"><b>고칠 점 ${check.errors.length}개</b><ul style="margin:4px 0 0;padding-left:18px">${check.errors.slice(0, 8).map((e) => html`<li key=${e}>${e}</li>`)}</ul><//>` : null}

    ${mode === 'json' ? html`<${Card} title="전략 JSON" sub="중첩 조건(all/any/not), 배수(mul/add), 연속 조건(for) 등 모든 문법을 쓸 수 있습니다">
      <textarea class="input code" rows="26" spellcheck="false" value=${json} onInput=${(e) => onJson(e.target.value)}></textarea>
    <//>` : html`
      <${Card} title="기본 정보">
        <div class="form-grid">
          <${Field} label="전략 이름"><input class="input" value=${spec.name} onInput=${(e) => up({ name: e.target.value })} placeholder="예: RSI 눌림목 매수" /><//>
          <${Field} label="ID (영문 소문자·숫자·밑줄)"><input class="input" value=${spec.id} disabled=${editing} onInput=${(e) => up({ id: e.target.value })} /><//>
          <${Field} label="시장"><select class="input" value=${spec.market} onChange=${(e) => up({ market: e.target.value })}>
            <option value="any">공용</option><option value="stock">주식</option><option value="crypto">가상자산</option></select><//>
          <${Field} label="봉 단위"><select class="input" value=${spec.timeframe} onChange=${(e) => up({ timeframe: e.target.value })}>
            ${meta.timeframes.map((t) => html`<option key=${t} value=${t}>${TF_LABEL[t] || t}</option>`)}</select><//>
        </div>
        <div style="margin-top:12px"><${Field} label="설명"><textarea class="input" rows="2" value=${spec.description} onInput=${(e) => up({ description: e.target.value })}></textarea><//></div>
      <//>

      <${Card} title="보조지표" sub="조건에서 쓸 지표를 추가합니다. 별칭으로 조건에서 참조합니다">
        <div class="stack" style="gap:8px">
          ${spec.indicators.map((ind, i) => {
            const m = metaOf(ind.type);
            return html`<div key=${i} class="builder-row ind">
              <input class="input sm" aria-label="별칭" value=${ind.id} onInput=${(e) => setIndicator(i, { id: e.target.value })} />
              <select class="input sm" aria-label="지표 종류" value=${ind.type} onChange=${(e) => changeType(i, e.target.value)}>
                ${Object.entries(CATEGORY).map(([cat, label]) => html`<optgroup key=${cat} label=${label}>
                  ${inds.filter((x) => x.category === cat).map((x) => html`<option key=${x.key} value=${x.key}>${x.label}</option>`)}</optgroup>`)}
              </select>
              <div class="row wrap" style="gap:6px">${m ? m.params.map((p) => html`<label key=${p.name} class="row small muted" style="gap:4px" title=${p.desc}>${p.name}
                ${p.kind === 'source'
                  ? html`<select class="input sm" style="width:auto" value=${ind.params[p.name] === undefined ? p.default : ind.params[p.name]} onChange=${(e) => setIndicator(i, { params: { ...ind.params, [p.name]: e.target.value } })}>
                      ${refs.filter(([v]) => v !== ind.id && !v.startsWith(`${ind.id}.`)).map(([v]) => html`<option key=${v} value=${v}>${v}</option>`)}</select>`
                  : html`<input class="input sm num" style="width:72px" list="builder-refs" value=${ind.params[p.name] === undefined ? p.default : ind.params[p.name]}
                      onChange=${(e) => setIndicator(i, { params: { ...ind.params, [p.name]: numOrParam(e.target.value) === undefined ? p.default : numOrParam(e.target.value) } })} />`}
              </label>`) : null}</div>
              <button class="x-btn" aria-label="지표 삭제" onClick=${() => up({ indicators: spec.indicators.filter((_, j) => j !== i) })}>×</button>
            </div>`;
          })}
          <div><button class="btn sm" onClick=${addIndicator}><${Icon} name="plus" />지표 추가</button></div>
          ${spec.indicators.length ? html`<div class="hint">${spec.indicators.map((ind) => { const m = metaOf(ind.type); return m && m.desc ? `${ind.id}: ${m.desc}` : null; }).filter(Boolean).join(' · ')}</div>` : null}
        </div>
      <//>

      <${CondEditor} title="진입 조건 (매수)" hint="봉 마감 시 평가 → 다음 봉 시가에 매수. 오른쪽 값에 직전 봉 값은 지표[1]처럼 적습니다"
        node=${spec.entry} onChange=${(n) => up({ entry: n || { all: [] } })} refs=${refs} />
      <${CondEditor} title="청산 조건 (매도)" hint="비워 두면 아래 리스크 규칙으로만 청산합니다" optional
        node=${spec.exit} onChange=${(n) => { const next = { ...spec }; if (n) next.exit = n; else delete next.exit; setSpec(next); }} refs=${refs} />

      <${Card} title="리스크 관리" sub="비워 두면 사용하지 않습니다. 값에 $파라미터를 쓸 수 있습니다">
        <div class="form-grid">${RISK_FIELDS.map(([k, label]) => html`<${Field} key=${k} label=${label}>
          <input class="input sm num" value=${spec.risk[k] === undefined || spec.risk[k] === null ? '' : spec.risk[k]} onChange=${(e) => setRisk(k, e.target.value)} /><//>`)}</div>
      <//>

      <${Card} title="탐색 파라미터" sub="전략 탐색에서 자동으로 바꿔 볼 값. 지표 파라미터·조건·리스크에 $이름으로 적어 연결합니다"
        action=${html`<button class="btn sm" onClick=${addParam}><${Icon} name="plus" />추가</button>`}>
        <div class="stack" style="gap:8px">
          ${Object.entries(spec.params || {}).map(([name, p]) => html`<div key=${name} class="builder-row param">
            <input class="input sm" aria-label="이름" value=${name} onChange=${(e) => renameParam(name, e.target.value.trim() || name)} />
            ${['default', 'min', 'max', 'step'].map((k) => html`<input key=${k} class="input sm num" type="number" step="any" title=${{ default: '기본값', min: '최소', max: '최대', step: '간격' }[k]} aria-label=${k} value=${p[k]} onInput=${(e) => setParam(name, { [k]: parseFloat(e.target.value) })} />`)}
            <select class="input sm" aria-label="형식" value=${p.type} onChange=${(e) => setParam(name, { type: e.target.value })}><option value="int">정수</option><option value="float">실수</option></select>
            <button class="x-btn" aria-label="파라미터 삭제" onClick=${() => { const params = { ...spec.params }; delete params[name]; up({ params }); }}>×</button>
          </div>`)}
          ${Object.keys(spec.params || {}).length ? html`<div class="hint">순서: 이름 · 기본값 · 최소 · 최대 · 간격 · 형식</div>` : html`<div class="hint">파라미터가 없으면 전략 탐색에서 기본 설정 그대로 평가합니다.</div>`}
        </div>
      <//>
    `}

    ${check && check.ok ? html`<${Card} title="규칙 미리보기" action=${html`<span class="badge good"><${Icon} name="check" />검증 통과</span>`}>
      <div class="grid cols-2">
        <div><div class="label" style="margin-bottom:6px">진입 (매수)</div><${CondTree} node=${check.view.entry} /></div>
        <div><div class="label" style="margin-bottom:6px">청산 (매도)</div><${CondTree} node=${check.view.exit} />
          <div class="chips" style="margin-top:8px">${check.view.risk.map((r) => html`<span key=${r} class="tag">${r}</span>`)}</div></div>
      </div>
    <//>` : null}

    ${bt ? html`<${Card} title="백테스트 결과"><div class="stack"><${SimWarning} /><${MetricsGrid} m=${bt.metrics} /><${EquityChart} result=${bt} /></div><//>` : null}
  </div>`;
}
