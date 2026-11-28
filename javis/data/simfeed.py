"""결정론적 가상 시세 생성기.

실제 API 연결 전까지 한국투자증권·업비트 시세를 대신한다. 특징:

  - 임의 접근: 가격은 (종목 시드, 1분봉 인덱스)의 순수 함수라 상태 저장 없이 어느 시점이든
    같은 값이 나온다. 재시작·배속 변경·백테스트/실시간 간에 시세가 항상 일치한다.
  - 1분봉이 기준이고 상위 타임프레임은 1분봉을 집계해 만든다(봉 간 정합성 보장).
  - 가격 경로 = 중점 변위법(midpoint displacement)으로 만든 브라운 운동 + 변동성 군집
    + 며칠~몇 달 주기의 완만한 추세 국면 + (주식) 장 시작 갭.

합성 데이터이므로 여기서 나온 백테스트 수익률은 시스템 동작 검증용일 뿐,
실제 시장에서의 전략 성과를 뜻하지 않는다.
"""

from __future__ import annotations

import math
import threading

import numpy as np
import pandas as pd

from javis.brokers.rules import rules_for
from javis.data.market import CANDLE_COLUMNS, UNIVERSE, MarketData, SymbolInfo
from javis.timeutil import calendar_for, tf_minutes

_MASK = 0xFFFFFFFFFFFFFFFF
_M1 = np.uint64(0xBF58476D1CE4E5B9)
_M2 = np.uint64(0x94D049BB133111EB)
_S30, _S27, _S31, _S11, _S16, _S32, _S48 = (np.uint64(n) for n in (30, 27, 31, 11, 16, 32, 48))
_U16 = np.uint64(0xFFFF)

_VOL_BLOCK_BITS = 10  # 변동성 군집 블록 = 1024분
_MAX_CACHE_BARS = 8000
_CHUNK = 1 << 18


def _mix(x: np.ndarray, seed: int) -> np.ndarray:
    """splitmix64 기반 정수 해시 (벡터화)."""
    salt = np.uint64((seed * 0x9E3779B97F4A7C15 + 0x632BE59BD9B4E019) & _MASK)
    z = np.asarray(x).astype(np.uint64) + salt
    z = (z ^ (z >> _S30)) * _M1
    z = (z ^ (z >> _S27)) * _M2
    return z ^ (z >> _S31)


def _hash01(x: np.ndarray, seed: int) -> np.ndarray:
    """[0, 1) 균등 난수."""
    return (_mix(x, seed) >> _S11).astype(np.float64) * (1.0 / 9007199254740992.0)


def _gauss(x: np.ndarray, seed: int) -> np.ndarray:
    """근사 표준정규 난수 (16비트 균등 4개의 합, Irwin–Hall)."""
    z = _mix(x, seed)
    total = (
        (z & _U16).astype(np.float64)
        + ((z >> _S16) & _U16).astype(np.float64)
        + ((z >> _S32) & _U16).astype(np.float64)
        + (z >> _S48).astype(np.float64)
    )
    # 합의 평균 2*65535, 분산 4*(65536^2-1)/12
    return (total - 131070.0) / 37837.2271


def _vnoise(x: np.ndarray, seed: int, period: int) -> np.ndarray:
    """주기 period의 부드러운 값 잡음 [-1, 1]."""
    x = np.asarray(x, dtype=np.int64)
    j = x // period
    f = (x - j * period).astype(np.float64) / period
    j0 = int(j.min())
    lattice = _hash01(np.arange(j0, int(j.max()) + 2, dtype=np.int64), seed) * 2.0 - 1.0
    k = j - j0
    a = lattice[k]
    b = lattice[k + 1]
    f = f * f * (3.0 - 2.0 * f)
    return a + (b - a) * f


def _vol_mod(x: np.ndarray, seed: int) -> np.ndarray:
    """변동성 군집 계수. 1024분 블록 안에서는 상수(중점 변위의 일관성 유지)."""
    return np.exp(0.55 * _vnoise(np.asarray(x, dtype=np.int64) >> _VOL_BLOCK_BITS, seed + 77, 12))


def _bm_path(i0: int, i1: int, seed: int, levels: int) -> np.ndarray:
    """인덱스 [i0, i1)에서의 단위 변동성 브라운 경로 값 (스텝당 표준편차 ≈ 1).

    최상위 격자(간격 2^levels)의 값은 서로 독립이라 장기적으로는 평균 회귀하고,
    그 사이는 중점 변위법으로 채워 미세 스케일에서 독립 증분을 갖는다.
    """
    top = 1 << levels
    j0 = i0 >> levels
    j1 = ((i1 - 1) >> levels) + 1
    pts = np.arange(j0, j1 + 1, dtype=np.int64) << levels
    vals = _gauss(pts >> levels, seed) * math.sqrt(top / 2.0)
    length = top
    while length > 1 and len(pts) > 1:
        half = length >> 1
        mids = pts[:-1] + half
        disp = _gauss(mids, seed + 1) * (math.sqrt(length) * 0.5)
        if length <= (1 << _VOL_BLOCK_BITS):
            disp *= _vol_mod(mids, seed)
        midvals = (vals[:-1] + vals[1:]) * 0.5 + disp
        new_pts = np.empty(len(pts) * 2 - 1, dtype=np.int64)
        new_vals = np.empty(len(pts) * 2 - 1, dtype=np.float64)
        new_pts[0::2] = pts
        new_pts[1::2] = mids
        new_vals[0::2] = vals
        new_vals[1::2] = midvals
        length = half
        lo = max(int((i0 - new_pts[0]) // length), 0)
        hi = int((i1 - 1 - new_pts[0] + length - 1) // length) + 1
        pts = new_pts[lo:hi]
        vals = new_vals[lo:hi]
    start = i0 - int(pts[0])
    return vals[start : start + (i1 - i0)]


# 시장 종류별 생성 파라미터. `scale`은 실현 일간 변동성이 SymbolInfo.daily_vol에
# 맞도록 실측으로 보정한 계수(tests/test_simfeed.py에서 검증).
_GEN = {
    "crypto": {"levels": 19, "scale": 0.97, "gap": 0.0, "trend_days": (4, 16, 64)},
    "stock": {"levels": 17, "scale": 0.89, "gap": 0.35, "trend_days": (5, 20, 80)},
}
_TREND_WEIGHT = 0.35


class SimFeed(MarketData):
    source = "sim"

    def __init__(self, universe: list[SymbolInfo] | None = None):
        self._universe = list(universe or UNIVERSE)
        self._by_symbol = {s.symbol: s for s in self._universe}
        self._cache: dict[tuple[str, str], tuple[int, dict[str, np.ndarray]]] = {}
        self._quote_cache: dict[str, dict] = {}
        self._minute_cache: dict[tuple[str, int], tuple] = {}
        self._lock = threading.RLock()

    # --- 유니버스 ---------------------------------------------------------
    def symbols(self, kind: str | None = None) -> list[SymbolInfo]:
        return [s for s in self._universe if kind is None or s.kind == kind]

    def info(self, symbol: str) -> SymbolInfo:
        try:
            return self._by_symbol[symbol]
        except KeyError:
            raise KeyError(f"알 수 없는 종목: {symbol}") from None

    # --- 1분봉 생성 -------------------------------------------------------
    def _level(self, info: SymbolInfo, i0: int, i1: int) -> np.ndarray:
        """인덱스 [i0, i1)의 로그 가격(갭 제외)."""
        gen = _GEN[info.kind]
        cal = calendar_for(info.kind)
        sigma_m = info.daily_vol / math.sqrt(cal.bars_per_day)
        idx = np.arange(i0, i1, dtype=np.int64)
        level = gen["scale"] * sigma_m * _bm_path(i0, i1, info.seed, gen["levels"])
        for n, days in enumerate(gen["trend_days"]):
            amp = _TREND_WEIGHT * info.daily_vol * math.sqrt(days)
            level = level + amp * _vnoise(idx, info.seed + 500 + n, days * cal.bars_per_day)
        return level + math.log(info.base_price)

    def _minute_arrays(self, info: SymbolInfo, i0: int, i1: int):
        """1분봉 [i0, i1)의 (open, high, low, close, volume)."""
        gen = _GEN[info.kind]
        cal = calendar_for(info.kind)
        rules = rules_for(info.kind)
        seed = info.seed
        sigma_m = info.daily_vol / math.sqrt(cal.bars_per_day)
        idx = np.arange(i0, i1, dtype=np.int64)
        level = self._level(info, i0 - 1, i1)  # 직전 봉 포함
        if gen["gap"] > 0:
            # 장 시작 갭: 일 단위 브라운 경로(독립 증분)라 갭이 다음 날 되돌려지지 않는다.
            days = np.arange(i0 - 1, i1, dtype=np.int64) // cal.bars_per_day
            d0 = int(days[0])
            gap_path = _bm_path(d0, int(days[-1]) + 1, seed + 303, 10)
            gap = gen["gap"] * info.daily_vol * gap_path[days - d0]
            close_raw = np.exp(level + gap)
            open_raw = np.exp(level[:-1] + gap[1:])  # 직전 종가 수준 + 당일 갭
        else:
            close_raw = np.exp(level)
            open_raw = close_raw[:-1]
        c = rules.round_prices(close_raw[1:])
        o = rules.round_prices(open_raw)
        eff = gen["scale"] * sigma_m * _vol_mod(idx, seed)
        hi = np.maximum(o, c) * np.exp(eff * 0.45 * np.abs(_gauss(idx, seed + 11)))
        lo = np.minimum(o, c) * np.exp(-eff * 0.45 * np.abs(_gauss(idx, seed + 12)))
        h = np.maximum(rules.round_prices(hi), np.maximum(o, c))
        l = np.minimum(rules.round_prices(lo), np.minimum(o, c))
        move = np.abs(np.log(c / o)) / sigma_m
        # 거래량: 분 단위 잡음 × 일 단위 충격(가끔 평소의 몇 배) × 완만한 주기 × 변동성 군집 × 가격 변동
        day_idx = idx // cal.bars_per_day
        vol = info.minute_volume * np.exp(
            0.6 * _vnoise(idx, seed + 21, 180)
            + 0.55 * _gauss(idx, seed + 22)
            + 0.5 * _gauss(day_idx, seed + 23)
            + 0.4 * _vnoise(idx, seed + 24, cal.bars_per_day * 9)
        ) * _vol_mod(idx, seed) ** 1.5 * (0.6 + 0.9 * np.minimum(move, 8.0))
        if info.kind == "stock":
            pos = (idx % cal.bars_per_day - 195.0) / 195.0
            vol = np.round(vol * (0.7 + 2.3 * pos * pos))
        else:
            vol = np.round(vol, 4)
        return o, h, l, c, vol

    def minute_bars(self, symbol: str, i0: int, i1: int) -> dict[str, np.ndarray]:
        info = self.info(symbol)
        cal = calendar_for(info.kind)
        o, h, l, c, v = self._minute_arrays(info, i0, i1)
        idx = np.arange(i0, i1, dtype=np.int64)
        return {"idx": idx, "ts": cal.idx_to_ts(idx), "open": o, "high": h, "low": l, "close": c, "volume": v}

    # --- 타임프레임 집계 --------------------------------------------------
    def _aggregate(self, info: SymbolInfo, tf: str, b0: int, b1: int) -> dict[str, np.ndarray]:
        """버킷 [b0, b1)의 완성 봉."""
        cal = calendar_for(info.kind)
        parts: list[dict[str, np.ndarray]] = []
        per_day = cal.buckets_per_day(tf)
        step = max(1, _CHUNK // max(tf_minutes(tf) if per_day > 1 else cal.bars_per_day, 1))
        b = b0
        while b < b1:
            be = min(b + step, b1)
            i0 = cal.bucket_range(b, tf)[0]
            i1 = cal.bucket_range(be - 1, tf)[1]
            o, h, l, c, v = self._minute_arrays(info, i0, i1)
            idx = np.arange(i0, i1, dtype=np.int64)
            bucket = cal.bucket_of_idx(idx, tf)
            starts = np.flatnonzero(np.diff(bucket, prepend=bucket[0] - 1))
            ends = np.append(starts[1:], len(idx)) - 1
            first_idx = idx[starts]
            parts.append(
                {
                    "bucket": bucket[starts],
                    "ts": cal.idx_to_ts(first_idx),
                    "open": o[starts],
                    "high": np.maximum.reduceat(h, starts),
                    "low": np.minimum.reduceat(l, starts),
                    "close": c[ends],
                    "volume": np.add.reduceat(v, starts),
                    "day": cal.day_of_idx(first_idx),
                }
            )
            b = be
        if not parts:
            return {k: np.empty(0) for k in ("bucket", "ts", "open", "high", "low", "close", "volume", "day")}
        return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}

    def _bars(self, info: SymbolInfo, tf: str, b0: int, b1: int) -> dict[str, np.ndarray]:
        """버킷 [b0, b1) 완성 봉 (캐시 사용)."""
        key = (info.symbol, tf)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                c0, arrays = cached
                c1 = c0 + len(arrays["ts"])
                if b0 >= c0 and b1 <= c1:
                    return {k: a[b0 - c0 : b1 - c0] for k, a in arrays.items()}
                if c0 <= b0 <= c1 and b1 - c0 <= _MAX_CACHE_BARS * 2:
                    tail = self._aggregate(info, tf, c1, b1)
                    arrays = {k: np.concatenate([arrays[k], tail[k]]) for k in arrays}
                    cut = min(len(arrays["ts"]) - _MAX_CACHE_BARS, b0 - c0)
                    if len(arrays["ts"]) > _MAX_CACHE_BARS * 2 and cut > 0:
                        arrays = {k: a[cut:] for k, a in arrays.items()}
                        c0 += cut
                    self._cache[key] = (c0, arrays)
                    return {k: a[b0 - c0 : b1 - c0] for k, a in arrays.items()}
                if b0 < c0 <= b1 <= c1 and c1 - b0 <= _MAX_CACHE_BARS * 2:
                    head = self._aggregate(info, tf, b0, c0)
                    arrays = {k: np.concatenate([head[k], arrays[k]]) for k in arrays}
                    self._cache[key] = (b0, arrays)
                    return {k: a[: b1 - b0] for k, a in arrays.items()}
            arrays = self._aggregate(info, tf, b0, b1)
            if b1 - b0 <= _MAX_CACHE_BARS * 2:
                self._cache[key] = (b0, arrays)
            return arrays

    def candles(
        self, symbol: str, tf: str, end_ts: int, count: int, include_forming: bool = False
    ) -> pd.DataFrame:
        info = self.info(symbol)
        cal = calendar_for(info.kind)
        tf_minutes(tf)
        n_closed = cal.closed_count(int(end_ts))
        cur_bucket = int(cal.bucket_of_idx(n_closed, tf))
        b1 = cur_bucket  # 마지막 완성 버킷 + 1
        b0 = max(b1 - int(count), 0)
        arrays = self._bars(info, tf, b0, b1)
        per_day = cal.buckets_per_day(tf)
        cols = {k: arrays[k] for k in ("ts", "open", "high", "low", "close", "volume", "day")}
        cols["bar_in_day"] = arrays["bucket"] % per_day if per_day > 1 else np.zeros(len(arrays["ts"]), dtype=np.int64)
        if include_forming:
            forming = self._forming_bar(info, tf, cur_bucket, n_closed, int(end_ts))
            if forming is not None:
                forming["bar_in_day"] = cur_bucket % per_day if per_day > 1 else 0
                cols = {k: np.append(v, forming[k]) for k, v in cols.items()}
        for k in ("ts", "day", "bar_in_day"):
            cols[k] = np.asarray(cols[k], dtype=np.int64)
        df = pd.DataFrame(cols)
        return df[CANDLE_COLUMNS]

    def _forming_bar(self, info: SymbolInfo, tf: str, bucket: int, n_closed: int, ts: int) -> dict | None:
        cal = calendar_for(info.kind)
        start, _end = cal.bucket_range(bucket, tf)
        is_open = cal.is_open(ts)
        if n_closed <= start and not is_open:
            return None
        o_ = h_ = l_ = c_ = None
        vol = 0.0
        if n_closed > start:
            o, h, l, c, v = self._minute_arrays(info, start, n_closed)
            o_, h_, l_, c_, vol = float(o[0]), float(h.max()), float(l.min()), float(c[-1]), float(v.sum())
        if is_open:
            px = self.price(info.symbol, ts)
            if o_ is None:
                bo, *_ = self._minute_bar(info, n_closed)
                o_ = h_ = l_ = bo
            h_, l_, c_ = max(h_, px), min(l_, px), px
        return {
            "ts": int(cal.idx_to_ts(start)),
            "open": o_,
            "high": h_,
            "low": l_,
            "close": c_,
            "volume": vol,
            "day": int(cal.day_of_idx(start)),
        }

    # --- 현재가 ----------------------------------------------------------
    def _minute_bar(self, info: SymbolInfo, idx: int) -> tuple:
        key = (info.symbol, idx)
        with self._lock:
            cached = self._minute_cache.get(key)
            if cached is not None:
                return cached
        o, h, l, c, v = self._minute_arrays(info, idx, idx + 1)
        bar = (float(o[0]), float(h[0]), float(l[0]), float(c[0]), float(v[0]))
        with self._lock:
            if len(self._minute_cache) > 400:
                self._minute_cache.clear()
            self._minute_cache[key] = bar
        return bar

    def price(self, symbol: str, ts: int) -> float:
        info = self.info(symbol)
        cal = calendar_for(info.kind)
        n_closed = cal.closed_count(int(ts))
        if not cal.is_open(int(ts)):
            return self._minute_bar(info, n_closed - 1)[3]
        o, h, l, c, _v = self._minute_bar(info, n_closed)
        frac = min(max((ts - int(cal.idx_to_ts(n_closed))) / 60.0, 0.0), 1.0)
        u = _hash01(np.array([n_closed, n_closed + 1_000_003], dtype=np.int64), info.seed + 41)
        t1 = 0.15 + 0.3 * float(u[0])
        t2 = 0.55 + 0.3 * float(u[1])
        first, second = (h, l) if (n_closed + info.seed) % 2 == 0 else (l, h)
        px = float(np.interp(frac, [0.0, t1, t2, 1.0], [o, first, second, c]))
        return rules_for(info.kind).round_price(px)

    def quote(self, symbol: str, ts: int) -> dict:
        info = self.info(symbol)
        cal = calendar_for(info.kind)
        ts = int(ts)
        n_closed = cal.closed_count(ts)
        is_open = cal.is_open(ts)
        day = int(cal.day_of_idx(n_closed if is_open else n_closed - 1))
        day_start = day * cal.bars_per_day
        with self._lock:
            q = self._quote_cache.get(symbol)
            if q is None or q["day"] != day or q["n"] > n_closed:
                prev_close = self._minute_bar(info, day_start - 1)[3]
                q = {"day": day, "n": day_start, "open": None, "high": None, "low": None,
                     "volume": 0.0, "prev_close": prev_close}
            if n_closed > q["n"]:
                o, h, l, _c, v = self._minute_arrays(info, q["n"], n_closed)
                q = dict(q)
                if q["open"] is None:
                    q["open"] = float(o[0])
                q["high"] = float(h.max()) if q["high"] is None else max(q["high"], float(h.max()))
                q["low"] = float(l.min()) if q["low"] is None else min(q["low"], float(l.min()))
                q["volume"] += float(v.sum())
                q["n"] = n_closed
            self._quote_cache[symbol] = q
        price = self.price(symbol, ts)
        open_ = q["open"] if q["open"] is not None else price
        high = max(q["high"], price) if q["high"] is not None else price
        low = min(q["low"], price) if q["low"] is not None else price
        prev = q["prev_close"]
        return {
            "symbol": symbol,
            "price": price,
            "prev_close": prev,
            "change": price - prev,
            "change_pct": (price / prev - 1.0) * 100.0 if prev else 0.0,
            "open": open_,
            "high": high,
            "low": low,
            "volume": q["volume"],
            "is_open": is_open,
        }
