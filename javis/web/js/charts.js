// 차트 컴포넌트 (TradingView Lightweight Charts 래퍼)
import { html, useEffect, useRef, useState, useContext } from '../vendor/preact-htm.js';
import { createChart, CrosshairMode, LineStyle } from '../vendor/lightweight-charts.mjs';
import { AppContext } from './ui.js';
import { KST_OFFSET, price as fmtPrice, wonCompact, num, pct } from './format.js';

const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
// 지표 선 색: 검증된 범주형 팔레트를 정해진 순서로 사용 (캔들의 빨강·파랑과 겹치지 않는 색)
const seriesColor = (i) => cssVar(`--series-${(i % 6) + 1}`);
const HIDDEN_OUTPUTS = new Set(['direction', 'pctb', 'bandwidth', 'range']);
const OUTPUT_LABEL = {
  macd: '', adx: '', value: '', signal: '시그널', hist: '히스토그램', plus_di: '+DI', minus_di: '-DI', upper: '상단', lower: '하단',
  middle: '중심', k: '%K', d: '%D', tenkan: '전환선', kijun: '기준선', span_a: '선행A', span_b: '선행B', cloud_top: '구름 상단',
  cloud_bottom: '구름 하단', line: '', target: '목표가', osc: '', up: 'Up', down: 'Down', close: '종가', high: '고가', low: '저가', day_open: '당일 시가',
};
const compactNum = (v) => {
  const a = Math.abs(v);
  if (a >= 1e8) return `${(v / 1e8).toFixed(2)}억`;
  if (a >= 1e6) return `${(v / 1e4).toFixed(0)}만`;
  return num(v, a >= 1000 ? 0 : 2);
};

function baseOptions() {
  const muted = cssVar('--muted-line');
  return {
    autoSize: true,
    layout: {
      background: { color: 'transparent' }, textColor: cssVar('--text-2'), fontSize: 11,
      fontFamily: getComputedStyle(document.body).fontFamily,
    },
    grid: { vertLines: { color: cssVar('--grid') }, horzLines: { color: cssVar('--grid') } },
    rightPriceScale: { borderVisible: false, minimumWidth: 76 },
    timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false, rightOffset: 2 },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: muted, width: 1, style: LineStyle.Solid, labelBackgroundColor: cssVar('--surface-3') },
      horzLine: { color: muted, width: 1, style: LineStyle.Solid, labelBackgroundColor: cssVar('--surface-3') },
    },
    handleScroll: { vertTouchDrag: false },
    localization: { locale: 'ko-KR' },
  };
}

const toTime = (ts) => ts + KST_OFFSET;

function priceFormatFor(v) {
  const a = Math.abs(v || 0);
  if (a >= 100) return { type: 'price', precision: 0, minMove: 1 };
  if (a >= 10) return { type: 'price', precision: 2, minMove: 0.01 };
  if (a >= 1) return { type: 'price', precision: 3, minMove: 0.001 };
  return { type: 'price', precision: 4, minMove: 0.0001 };
}

function lineData(candles, values) {
  return candles.map((c, i) => (values[i] === null || values[i] === undefined ? { time: toTime(c[0]) } : { time: toTime(c[0]), value: values[i] }));
}

/**
 * 가격 차트: 캔들 + 거래량 + 지표(가격 축에 겹치는 지표는 본 차트, 나머지는 아래 보조 차트).
 * props: candles [[ts,o,h,l,c,v]], indicators [{id,label,overlay,outputs}], signals {entry,exit}, trades [{ts,side,price}]
 */
export function PriceChart({ candles, indicators, signals, trades, height = 360 }) {
  const { theme } = useContext(AppContext);
  const mainRef = useRef(null);
  const subRefs = useRef([]);
  const [legend, setLegend] = useState(null);
  const subs = (indicators || []).filter((i) => !i.overlay).slice(0, 3);
  const overlays = (indicators || []).filter((i) => i.overlay);
  const shape = `${theme}|${(indicators || []).map((i) => i.id).join(',')}`;
  const store = useRef({});

  // 차트 생성 (테마·지표 구성이 바뀌면 다시 만든다)
  useEffect(() => {
    if (!mainRef.current) return undefined;
    const charts = [];
    const main = createChart(mainRef.current, { ...baseOptions(), localization: { locale: 'ko-KR', priceFormatter: (v) => fmtPrice(v) } });
    charts.push(main);
    const up = cssVar('--up-mark'), down = cssVar('--down-mark');
    const candle = main.addCandlestickSeries({
      upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false,
      priceLineVisible: true, priceLineColor: cssVar('--muted-line'), priceLineStyle: LineStyle.Solid, priceLineWidth: 1,
    });
    const volume = main.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false });
    main.priceScale('vol').applyOptions({ scaleMargins: { top: 0.84, bottom: 0 }, visible: false });
    main.priceScale('right').applyOptions({ scaleMargins: { top: 0.12, bottom: 0.2 } });
    const lines = [];
    let colorIdx = 0;
    overlays.forEach((ind) => {
      const color = seriesColor(colorIdx++);
      Object.keys(ind.outputs).filter((o) => !HIDDEN_OUTPUTS.has(o)).forEach((out, k) => {
        const s = main.addLineSeries({ color, lineWidth: k === 0 ? 2 : 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        lines.push({ ind, out, series: s, color, chart: 0 });
      });
    });
    subs.forEach((ind, n) => {
      const el = subRefs.current[n];
      if (!el) return;
      const base = baseOptions();
      const chart = createChart(el, {
        ...base,
        layout: { ...base.layout, attributionLogo: false },
        timeScale: { ...base.timeScale, visible: n === subs.length - 1 },
        localization: { locale: 'ko-KR', priceFormatter: compactNum },
      });
      chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.28, bottom: 0.08 } });
      charts.push(chart);
      Object.keys(ind.outputs).filter((o) => !HIDDEN_OUTPUTS.has(o)).forEach((out) => {
        const color = seriesColor(colorIdx++);
        const s = out === 'hist'
          ? chart.addHistogramSeries({ color, priceLineVisible: false, lastValueVisible: false })
          : chart.addLineSeries({ color, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false });
        lines.push({ ind, out, series: s, color, chart: n + 1 });
      });
    });
    main.timeScale().applyOptions({ visible: subs.length === 0 });

    // 차트 간 가로축 동기화
    let syncing = false;
    charts.forEach((c, i) => c.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (syncing || !range) return;
      syncing = true;
      charts.forEach((other, j) => { if (j !== i) other.timeScale().setVisibleLogicalRange(range); });
      syncing = false;
    }));
    // 십자선 위치의 값 읽기
    const onMove = (param) => {
      const st = store.current;
      if (!st.candles || !st.candles.length) return;
      let idx = st.candles.length - 1;
      if (param && param.time !== undefined) {
        const found = st.index.get(param.time);
        if (found !== undefined) idx = found;
      }
      setLegend(idx);
    };
    charts.forEach((c) => c.subscribeCrosshairMove(onMove));
    store.current = { ...store.current, charts, main, candle, volume, lines, fitted: false };
    return () => { charts.forEach((c) => c.remove()); store.current = { candles: store.current.candles, index: store.current.index }; };
  }, [shape]);

  // 데이터 반영
  useEffect(() => {
    const st = store.current;
    if (!st.main || !candles || !candles.length) return;
    const up = cssVar('--up-mark'), down = cssVar('--down-mark');
    st.candles = candles;
    st.index = new Map(candles.map((c, i) => [toTime(c[0]), i]));
    st.candle.applyOptions({ priceFormat: priceFormatFor(candles[candles.length - 1][4]) });
    st.candle.setData(candles.map((c) => ({ time: toTime(c[0]), open: c[1], high: c[2], low: c[3], close: c[4] })));
    st.volume.setData(candles.map((c) => ({ time: toTime(c[0]), value: c[5], color: (c[4] >= c[1] ? up : down) + '55' })));
    const byId = Object.fromEntries((indicators || []).map((i) => [i.id, i]));
    st.lines.forEach((l) => {
      const ind = byId[l.ind.id];
      if (ind && ind.outputs[l.out]) l.series.setData(lineData(candles, ind.outputs[l.out]));
    });
    // 매매 표시
    const markers = [];
    const barOf = (ts) => {
      let lo = 0, hi = candles.length - 1, ans = -1;
      while (lo <= hi) { const mid = (lo + hi) >> 1; if (candles[mid][0] <= ts) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
      return ans;
    };
    if (trades && trades.length) {
      trades.forEach((t) => {
        const i = barOf(t.ts);
        if (i < 0) return;
        markers.push(t.side === 'buy'
          ? { time: toTime(candles[i][0]), position: 'belowBar', color: up, shape: 'arrowUp', text: '매수' }
          : { time: toTime(candles[i][0]), position: 'aboveBar', color: down, shape: 'arrowDown', text: '매도' });
      });
    } else if (signals) {
      (signals.entry || []).forEach((ts) => { if (st.index.has(toTime(ts))) markers.push({ time: toTime(ts), position: 'belowBar', color: up, shape: 'arrowUp' }); });
      (signals.exit || []).forEach((ts) => { if (st.index.has(toTime(ts))) markers.push({ time: toTime(ts), position: 'aboveBar', color: down, shape: 'arrowDown' }); });
    }
    markers.sort((a, b) => a.time - b.time);
    st.candle.setMarkers(markers);
    if (!st.fitted) {
      st.fitted = true;
      const n = candles.length;
      // 화면 폭에 맞춰 처음 보여 줄 봉 수를 정한다 (좁은 화면에서 캔들이 뭉개지지 않게)
      const width = mainRef.current ? mainRef.current.clientWidth : 800;
      const visible = Math.max(40, Math.min(160, Math.round((width - 80) / 6.5)));
      const range = { from: Math.max(n - visible, 0) - 0.5, to: n + 2 };
      st.charts.forEach((c) => c.timeScale().setVisibleLogicalRange(range));
    }
    setLegend((cur) => (cur === null || cur >= candles.length - 2 ? candles.length - 1 : cur));
  }, [candles, indicators, signals, trades, shape]);

  const i = legend !== null && candles && candles[legend] ? legend : candles ? candles.length - 1 : -1;
  const c = i >= 0 ? candles[i] : null;
  const prev = i > 0 ? candles[i - 1][4] : c ? c[1] : null;
  const rawChg = c && prev ? (c[4] / prev - 1) * 100 : 0;
  const chg = Math.abs(rawChg) < 0.005 ? 0 : rawChg;
  const lineItems = (chartIdx) => (store.current.lines || []).filter((l) => l.chart === chartIdx).map((l) => {
    const ind = (indicators || []).find((x) => x.id === l.ind.id);
    const v = ind && ind.outputs[l.out] ? ind.outputs[l.out][i] : null;
    const suffix = OUTPUT_LABEL[l.out] === undefined ? l.out : OUTPUT_LABEL[l.out];
    const name = suffix ? `${l.ind.label} ${suffix}` : l.ind.label;
    return html`<span class="item"><span class="key" style=${`background:${l.color}`}></span>${name} <b>${v === null || v === undefined ? '-' : compactNum(v)}</b></span>`;
  });

  return html`<div>
    <div class="chart-box" style=${`height:${height}px`}>
      <div class="chart-legend">
        ${c ? html`<span class="item">시 <b>${fmtPrice(c[1])}</b></span><span class="item">고 <b>${fmtPrice(c[2])}</b></span>
          <span class="item">저 <b>${fmtPrice(c[3])}</b></span><span class="item">종 <b>${fmtPrice(c[4])}</b></span>
          <span class="item"><b class=${chg > 0 ? 'up' : chg < 0 ? 'down' : ''}>${pct(chg)}</b></span>` : null}
        ${lineItems(0)}
      </div>
      <div ref=${mainRef} style="height:100%"></div>
    </div>
    ${subs.map((ind, n) => html`<div key=${ind.id} class="chart-box subchart" style="height:${n === subs.length - 1 ? 132 : 108}px">
      <div class="chart-legend">${lineItems(n + 1)}</div>
      <div ref=${(el) => { subRefs.current[n] = el; }} style="height:100%"></div>
    </div>`)}
  </div>`;
}

/**
 * 선 차트 (평가금액 추이 등). series: [{name, data: [[ts, value]], color?, area?, muted?}]
 */
export function LineChart({ series, height = 240, format = wonCompact, baseline }) {
  const { theme } = useContext(AppContext);
  const ref = useRef(null);
  const store = useRef({});
  const [hover, setHover] = useState(null);
  const names = (series || []).map((s) => s.name).join('|');

  useEffect(() => {
    if (!ref.current) return undefined;
    const chart = createChart(ref.current, {
      ...baseOptions(),
      localization: { locale: 'ko-KR', priceFormatter: (v) => format(v) },
    });
    const accent = cssVar('--accent');
    const made = (series || []).map((s, k) => {
      const color = s.color || (s.muted ? cssVar('--muted-line') : k === 0 ? accent : seriesColor(k - 1));
      const opts = { color, lineColor: color, lineWidth: 2, priceLineVisible: false, lastValueVisible: !s.muted, crosshairMarkerRadius: 4 };
      const obj = s.area
        ? chart.addAreaSeries({ ...opts, topColor: color + '2e', bottomColor: color + '05' })
        : chart.addLineSeries(opts);
      return { obj, color, name: s.name };
    });
    chart.subscribeCrosshairMove((param) => {
      if (!param || param.time === undefined) { setHover(null); return; }
      setHover({ time: param.time, values: made.map((m) => { const d = param.seriesData.get(m.obj); return d ? d.value : null; }) });
    });
    store.current = { chart, made, fitted: false };
    return () => { chart.remove(); store.current = {}; };
  }, [theme, names]);

  useEffect(() => {
    const st = store.current;
    if (!st.chart) return;
    (series || []).forEach((s, k) => {
      const seen = new Set();
      const data = [];
      (s.data || []).forEach(([ts, v]) => { const t = toTime(ts); if (!seen.has(t) && v !== null) { seen.add(t); data.push({ time: t, value: v }); } });
      st.made[k].obj.setData(data);
    });
    if (baseline !== undefined && st.made[0] && !st.baseLine) {
      st.baseLine = st.made[0].obj.createPriceLine({ price: baseline, color: cssVar('--muted-line'), lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: false, title: '' });
    }
    if (!st.fitted && (series || []).some((s) => s.data && s.data.length > 1)) { st.fitted = true; st.chart.timeScale().fitContent(); }
  }, [series, theme, names]);

  const last = (s) => (s.data && s.data.length ? s.data[s.data.length - 1][1] : null);
  return html`<div class="chart-box" style=${`height:${height}px`}>
    <div class="chart-legend">
      ${(series || []).map((s, k) => {
        const made = store.current.made && store.current.made[k];
        const v = hover ? hover.values[k] : last(s);
        return html`<span class="item"><span class="key" style=${`background:${made ? made.color : 'var(--accent)'}`}></span>${s.name} <b>${v === null || v === undefined ? '-' : format(v)}</b></span>`;
      })}
    </div>
    <div ref=${ref} style="height:100%"></div>
  </div>`;
}
