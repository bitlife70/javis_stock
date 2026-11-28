// 서버 API 호출과 실시간 이벤트(SSE)
export class ApiError extends Error {
  constructor(status, detail, errors) {
    super(detail || `요청 실패 (${status})`);
    this.status = status;
    this.errors = errors || [];
  }
}

let onUnauthorized = () => {};
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

export async function api(path, { method = 'GET', body, params } = {}) {
  let url = `/api${path}`;
  if (params) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') qs.set(k, v);
    const s = qs.toString();
    if (s) url += `?${s}`;
  }
  const init = { method, credentials: 'same-origin', headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    throw new ApiError(0, '서버에 연결할 수 없습니다');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* 본문 없음 */ }
  if (!res.ok) {
    if (res.status === 401 && path !== '/login') onUnauthorized();
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg || JSON.stringify(d)).join('; ');
    throw new ApiError(res.status, detail, data && data.errors);
  }
  return data;
}

export const get = (path, params) => api(path, { params });
export const post = (path, body = {}) => api(path, { method: 'POST', body });
export const put = (path, body = {}) => api(path, { method: 'PUT', body });
export const del = (path) => api(path, { method: 'DELETE' });

// 서버 이벤트 구독. 반환값을 호출하면 해제.
const listeners = new Set();
let source = null;
function connect() {
  if (source) return;
  source = new EventSource('/api/events');
  source.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { return; }
    for (const fn of listeners) fn(msg);
  };
  source.onerror = () => { /* 브라우저가 자동 재연결 */ };
}
export function subscribe(fn) {
  listeners.add(fn);
  connect();
  return () => listeners.delete(fn);
}
export function closeEvents() {
  if (source) { source.close(); source = null; }
}

export async function pollJob(id, onUpdate, intervalMs = 1000) {
  for (;;) {
    const job = await get(`/jobs/${id}`);
    onUpdate(job);
    if (['done', 'error', 'cancelled'].includes(job.status)) return job;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}
