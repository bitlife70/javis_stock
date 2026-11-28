// 숫자·날짜 표시 형식
const KST = 9 * 3600;
const nf0 = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 0 });

export function won(v, { unit = true } = {}) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  return nf0.format(Math.round(v)) + (unit ? '원' : '');
}

// 큰 금액을 만/억 단위로 줄여 쓴다.
export function wonCompact(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  const a = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (a >= 1e12) return `${sign}${(a / 1e12).toFixed(2)}조`;
  if (a >= 1e8) return `${sign}${nf0.format(Math.round(a / 1e8))}억`;
  if (a >= 1e4) return `${sign}${nf0.format(Math.round(a / 1e4))}만`;
  return sign + nf0.format(Math.round(a));
}

export function price(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  const a = Math.abs(v);
  const digits = a >= 100 ? 0 : a >= 10 ? 2 : a >= 1 ? 3 : 4;
  return new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 0, maximumFractionDigits: digits }).format(v);
}

export function qty(v) {
  if (v === null || v === undefined) return '-';
  if (Number.isInteger(v)) return nf0.format(v);
  return new Intl.NumberFormat('ko-KR', { maximumFractionDigits: v >= 100 ? 2 : v >= 1 ? 4 : 8 }).format(v);
}

export function num(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  return new Intl.NumberFormat('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);
}

export function pct(v, digits = 2, signed = true) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  const s = signed && v > 0 ? '+' : '';
  return `${s}${v.toFixed(digits)}%`;
}

export function signedWon(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  const r = Math.round(v);
  return `${r > 0 ? '+' : ''}${nf0.format(r)}원`;
}

// 방향 클래스: 상승 빨강, 하락 파랑
export function dir(v) {
  if (v === null || v === undefined || Math.abs(v) < 1e-9) return 'flat';
  return v > 0 ? 'up' : 'down';
}
export function arrow(v) {
  if (v === null || v === undefined || Math.abs(v) < 1e-9) return '';
  return v > 0 ? '▲' : '▼';
}

function parts(ts) {
  const d = new Date((ts + KST) * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return { y: d.getUTCFullYear(), m: p(d.getUTCMonth() + 1), d: p(d.getUTCDate()), hh: p(d.getUTCHours()), mm: p(d.getUTCMinutes()), ss: p(d.getUTCSeconds()) };
}
export function dateTime(ts) {
  if (!ts) return '-';
  const t = parts(ts);
  return `${t.m}-${t.d} ${t.hh}:${t.mm}`;
}
export function fullDateTime(ts) {
  if (!ts) return '-';
  const t = parts(ts);
  return `${t.y}-${t.m}-${t.d} ${t.hh}:${t.mm}:${t.ss}`;
}
export function dateOnly(ts) {
  if (!ts) return '-';
  const t = parts(ts);
  return `${t.y}-${t.m}-${t.d}`;
}
export function clockTime(ts) {
  if (!ts) return '-';
  const t = parts(ts);
  return `${t.hh}:${t.mm}:${t.ss}`;
}
export const KST_OFFSET = KST;

export const MARKET_LABEL = { stock: '주식', crypto: '가상자산', any: '공용' };
export const BROKER_LABEL = { kis: '한국투자증권', upbit: '업비트' };
export const TF_LABEL = { '1m': '1분', '3m': '3분', '5m': '5분', '10m': '10분', '15m': '15분', '30m': '30분', '1h': '1시간', '4h': '4시간', '1d': '일봉' };
export const AUTHOR_LABEL = { builtin: '기본 제공', claude: 'Claude 제작', user: '직접 작성' };
