// 설정: 가상 시장 배속, 리스크 한도, Claude 연결, 계좌 초기화, 화면 테마
import { html, useState, useContext, useEffect } from '../../vendor/preact-htm.js';
import { post, put } from '../api.js';
import { AppContext, Card, Seg, Field, Banner, Loading, Icon, useApi, toast, toastError, confirmDialog } from '../ui.js';
import { won, fullDateTime } from '../format.js';

export function SettingsPage() {
  const { meta, summary, reloadSummary, themePref, setTheme } = useContext(AppContext);
  const settings = useApi('/settings');
  const ai = useApi('/ai/status');
  const [risk, setRisk] = useState(null);
  useEffect(() => { if (settings.data && !risk) setRisk(settings.data.risk); }, [settings.data]);
  if (!settings.data || !risk) return html`<${Loading} />`;
  const s = settings.data;
  const speed = summary ? summary.clock.speed : s.clock.speed;
  const offset = summary ? summary.clock.offset : s.clock.offset;

  const setSpeed = async (v) => { try { await post('/sim/speed', { speed: v }); reloadSummary(); settings.reload(); } catch (e) { toastError(e); } };
  const saveRisk = async () => {
    try { await put('/settings/risk', { daily_loss_limit_pct: Number(risk.daily_loss_limit_pct), max_order_krw: Number(risk.max_order_krw) }); toast('리스크 한도를 저장했습니다'); settings.reload(); } catch (e) { toastError(e); }
  };
  const reset = async () => {
    if (!(await confirmDialog({ title: '가상 계좌 초기화', danger: true, confirmText: '초기화',
      message: '가상 계좌 잔고, 봇, 주문·체결 내역, 로그를 모두 지우고 처음 상태로 되돌립니다.\n가상 시각도 현재 시각·1배속으로 돌아갑니다. 전략 라이브러리는 그대로 남습니다.' }))) return;
    try { await post('/sim/reset'); toast('가상 계좌를 초기화했습니다'); reloadSummary(); settings.reload(); } catch (e) { toastError(e); }
  };
  const logout = async () => { try { await post('/logout'); location.reload(); } catch (e) { toastError(e); } };
  const st = ai.data;

  return html`<div class="stack" style="max-width:820px">
    <${Banner} kind="info"><b>가상 연결 모드</b> — 한국투자증권·업비트에 실제로 연결되어 있지 않습니다. 시세는 합성 데이터이고 주문은 가상 계좌에서만 체결됩니다.<//>

    <${Card} title="가상 시장 배속" sub="배속을 올리면 가상 시각이 빨리 흘러 봇의 동작을 짧은 시간에 확인할 수 있습니다">
      <div class="stack">
        <${Seg} label="배속" value=${speed} onChange=${setSpeed} options=${s.clock.speeds.map((v) => [v, v === 1 ? '실시간' : `${v}배`])} />
        <dl class="kv">
          <dt>가상 시각</dt><dd>${fullDateTime(summary ? summary.now : s.clock.now)}</dd>
          <dt>실제 시각과의 차이</dt><dd>${Math.abs(offset) < 5 ? '없음' : `${(offset / 3600).toFixed(1)}시간 앞섬`}</dd>
        </dl>
        ${summary && summary.engine.lagging ? html`<div class="hint">엔진 처리 속도가 배속을 따라가지 못해 실제 진행은 설정보다 느립니다.</div>` : null}
        <div class="hint">60배 = 실제 1초에 가상 1분. 주식은 평일 09:00~15:30(KST)에만 거래되므로 배속을 올려도 장외 시간에는 주식 봇이 쉽니다.</div>
      </div>
    <//>

    <${Card} title="리스크 한도" sub="모든 봇에 공통으로 적용됩니다">
      <div class="stack">
        <div class="form-grid">
          <${Field} label="일일 손실 한도 (%)" hint="당일 손실이 이 비율을 넘으면 신규 진입을 멈춥니다. 0이면 사용 안 함">
            <input class="input num" type="number" min="0" max="100" step="0.5" value=${risk.daily_loss_limit_pct} onInput=${(e) => setRisk({ ...risk, daily_loss_limit_pct: e.target.value })} /><//>
          <${Field} label="1회 주문 금액 상한 (원)" hint="봇의 한 번 매수 금액 상한. 0이면 제한 없음">
            <input class="input num" type="number" min="0" step="100000" value=${risk.max_order_krw} onInput=${(e) => setRisk({ ...risk, max_order_krw: e.target.value })} /><//>
        </div>
        <div><button class="btn primary" onClick=${saveRisk}>저장</button></div>
      </div>
    <//>

    <${Card} title="Claude 연결" sub="전략 제작에 구독 계정으로 로그인한 Claude Code를 사용합니다"
      action=${st ? html`<span class=${`badge ${st.installed && st.logged_in ? 'good' : 'warning'}`}><span class="dot"></span>${st.installed && st.logged_in ? '연결됨' : st.installed ? '로그인 필요' : '미설치'}</span>` : null}>
      ${!st ? html`<${Loading} />` : html`<div class="stack">
        <dl class="kv">
          <dt>Claude Code</dt><dd>${st.installed ? st.bin : '설치되지 않음'}</dd>
          <dt>로그인</dt><dd>${st.logged_in ? (st.auth_method === 'oauth_token' || st.auth_method === 'claude.ai' ? '구독 계정' : st.auth_method || '완료') : '안 됨'}</dd>
          <dt>모델</dt><dd>${st.model || '-'}</dd>
        </dl>
        ${st.message ? html`<div class="hint">${st.message}</div>` : null}
        <div class="hint">서버 PC에서 <code>claude</code>를 실행해 /login 하면 됩니다. 화면 없는 서버는 <code>claude setup-token</code>으로 받은 토큰을 CLAUDE_CODE_OAUTH_TOKEN 환경변수에 넣으세요.</div>
        <div><button class="btn sm" onClick=${ai.reload}>상태 다시 확인</button></div>
      </div>`}
    <//>

    <${Card} title="가상 계좌">
      <div class="stack">
        <dl class="kv">
          <dt>한국투자증권 초기 예수금</dt><dd>${won(s.accounts.kis_initial_cash)}</dd>
          <dt>업비트 초기 예수금</dt><dd>${won(s.accounts.upbit_initial_cash)}</dd>
          ${meta.brokers.map((b) => html`<dt key=${b.id}>${b.name} 비용 가정</dt><dd>수수료 ${(s.fees[b.id].fee_rate * 100).toFixed(3)}% · 매도세 ${(s.fees[b.id].sell_tax_rate * 100).toFixed(2)}% · 슬리피지 ${(s.fees[b.id].slippage_bps / 100).toFixed(2)}%</dd>`)}
        </dl>
        <div class="hint">초기 예수금은 .env의 JAVIS_KIS_CASH / JAVIS_UPBIT_CASH로 바꿀 수 있습니다(초기화 후 적용).</div>
        <div><button class="btn danger" onClick=${reset}>가상 계좌 초기화</button></div>
      </div>
    <//>

    <${Card} title="화면">
      <div class="row between wrap">
        <${Seg} label="테마" value=${themePref} onChange=${setTheme} options=${[['auto', '시스템 설정'], ['light', '밝게'], ['dark', '어둡게']]} />
        ${s.auth_enabled ? html`<button class="btn" onClick=${logout}>로그아웃</button>` : html`<span class="hint">비밀번호 미설정 — 이 PC에서만 접속할 수 있습니다</span>`}
      </div>
    <//>

    <p class="hint">Javis Stock v${meta.version} · 차트: <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" style="text-decoration:underline">TradingView Lightweight Charts™</a></p>
  </div>`;
}
