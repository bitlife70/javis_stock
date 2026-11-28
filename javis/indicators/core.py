"""보조지표 구현과 레지스트리.

각 지표는 `Frame`(캔들 + 이미 계산된 지표 열)을 받아 {출력이름: 배열}을 돌려준다.
모든 지표는 과거 데이터만 사용한다(미래 참조 없음). 레지스트리 메타데이터는
전략 검증·UI·Claude 프롬프트에서 그대로 쓰인다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

PRICE_FIELDS = ("open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4")
BUILTIN_FIELDS = PRICE_FIELDS + ("bar_in_day",)


class IndicatorError(ValueError):
    pass


class Frame:
    """캔들 열과 계산된 지표 열을 이름으로 조회하는 컨테이너."""

    def __init__(self, df: pd.DataFrame):
        self.n = len(df)
        self.cols: dict[str, pd.Series] = {}
        for name in ("open", "high", "low", "close", "volume"):
            self.cols[name] = pd.Series(df[name].to_numpy(dtype=np.float64))
        if "bar_in_day" in df:
            self.cols["bar_in_day"] = pd.Series(df["bar_in_day"].to_numpy(dtype=np.float64))
        else:
            self.cols["bar_in_day"] = pd.Series(np.zeros(self.n))
        if "day" in df:
            self.day = df["day"].to_numpy(dtype=np.int64)
        else:
            self.day = np.arange(self.n, dtype=np.int64)
        self.ts = df["ts"].to_numpy(dtype=np.int64) if "ts" in df else np.arange(self.n, dtype=np.int64)

    def _derived(self, name: str) -> pd.Series | None:
        c = self.cols
        if name == "hl2":
            return (c["high"] + c["low"]) / 2.0
        if name == "hlc3":
            return (c["high"] + c["low"] + c["close"]) / 3.0
        if name == "ohlc4":
            return (c["open"] + c["high"] + c["low"] + c["close"]) / 4.0
        return None

    def has(self, name: str) -> bool:
        return name in self.cols or name in ("hl2", "hlc3", "ohlc4")

    def series(self, name: str) -> pd.Series:
        col = self.cols.get(name)
        if col is None:
            col = self._derived(name)
            if col is None:
                raise IndicatorError(f"알 수 없는 참조: {name!r}")
            self.cols[name] = col
        return col

    def add(self, name: str, values) -> None:
        arr = np.asarray(values, dtype=np.float64)
        if arr.shape != (self.n,):
            raise IndicatorError(f"지표 출력 길이 불일치: {name}")
        self.cols[name] = pd.Series(arr)

    # 자주 쓰는 열
    @property
    def open(self) -> pd.Series:
        return self.cols["open"]

    @property
    def high(self) -> pd.Series:
        return self.cols["high"]

    @property
    def low(self) -> pd.Series:
        return self.cols["low"]

    @property
    def close(self) -> pd.Series:
        return self.cols["close"]

    @property
    def volume(self) -> pd.Series:
        return self.cols["volume"]


@dataclass(frozen=True)
class Param:
    name: str
    default: float | int | str
    kind: str = "int"  # int | float | source
    min: float | None = None
    max: float | None = None
    desc: str = ""


@dataclass(frozen=True)
class Indicator:
    key: str
    label: str
    category: str  # trend | momentum | volatility | volume | price
    outputs: tuple[str, ...]
    fn: Callable[..., dict]
    params: tuple[Param, ...] = ()
    overlay: bool = False  # 가격 차트 위에 겹쳐 그리는 지표인가
    desc: str = ""

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "category": self.category,
            "outputs": list(self.outputs),
            "overlay": self.overlay,
            "desc": self.desc,
            "params": [
                {"name": p.name, "default": p.default, "kind": p.kind, "min": p.min, "max": p.max, "desc": p.desc}
                for p in self.params
            ],
        }


REGISTRY: dict[str, Indicator] = {}


def _register(key, label, category, outputs, params=(), overlay=False, desc=""):
    def deco(fn):
        REGISTRY[key] = Indicator(key, label, category, tuple(outputs), fn, tuple(params), overlay, desc)
        return fn

    return deco


def P(name="period", default=14, lo=1, hi=500, desc="기간"):
    return Param(name, default, "int", lo, hi, desc)


def PF(name, default, lo, hi, desc=""):
    return Param(name, default, "float", lo, hi, desc)


SRC = Param("source", "close", "source", desc="입력 값(가격 필드 또는 앞서 정의한 지표 id)")


def resolve_params(ind: Indicator, raw: dict) -> dict:
    """지표 파라미터 검증·형 변환. 알 수 없는 키, 범위 밖 값은 오류."""
    known = {p.name: p for p in ind.params}
    for key in raw:
        if key not in known:
            raise IndicatorError(
                f"지표 '{ind.key}'에 없는 파라미터 '{key}' (가능: {', '.join(known) or '없음'})"
            )
    out = {}
    for p in ind.params:
        value = raw.get(p.name, p.default)
        if p.kind == "source":
            if not isinstance(value, str):
                raise IndicatorError(f"'{ind.key}.{p.name}'는 문자열 참조여야 합니다")
            out[p.name] = value
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise IndicatorError(f"'{ind.key}.{p.name}'는 숫자여야 합니다: {value!r}")
        if isinstance(value, float) and not math.isfinite(value):
            raise IndicatorError(f"'{ind.key}.{p.name}' 값이 유효하지 않습니다")
        if p.kind == "int":
            if abs(value - round(value)) > 1e-9:
                raise IndicatorError(f"'{ind.key}.{p.name}'는 정수여야 합니다: {value!r}")
            value = int(round(value))
        else:
            value = float(value)
        if p.min is not None and value < p.min:
            raise IndicatorError(f"'{ind.key}.{p.name}'={value} 는 최소값 {p.min} 보다 작습니다")
        if p.max is not None and value > p.max:
            raise IndicatorError(f"'{ind.key}.{p.name}'={value} 는 최대값 {p.max} 보다 큽니다")
        out[p.name] = value
    return out


# ---------------------------------------------------------------------------
# 기본 연산
# ---------------------------------------------------------------------------
def sma(x: pd.Series, n: int) -> pd.Series:
    return x.rolling(n, min_periods=n).mean()


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def rma(x: pd.Series, n: int) -> pd.Series:
    """Wilder 평활."""
    return x.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def wma(x: pd.Series, n: int) -> pd.Series:
    if n <= 1:
        return x.astype("float64")
    w = np.arange(1, n + 1, dtype=np.float64)
    arr = x.to_numpy(dtype=np.float64)
    out = np.full(len(arr), np.nan)
    if len(arr) >= n:
        win = np.lib.stride_tricks.sliding_window_view(arr, n)
        out[n - 1 :] = win @ w / w.sum()
    return pd.Series(out)


def true_range(f: Frame) -> pd.Series:
    prev = f.close.shift(1)
    tr = pd.concat([f.high - f.low, (f.high - prev).abs(), (f.low - prev).abs()], axis=1).max(axis=1)
    tr.iloc[0] = f.high.iloc[0] - f.low.iloc[0] if f.n else np.nan
    return tr


def atr_series(f: Frame, n: int) -> pd.Series:
    return rma(true_range(f), n)


def _div(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = a / b
    out[~np.isfinite(out)] = np.nan
    return out


# ---------------------------------------------------------------------------
# 추세
# ---------------------------------------------------------------------------
@_register("sma", "단순이동평균(SMA)", "trend", ["value"], [P(default=20), SRC], overlay=True)
def _sma(f, period, source):
    return {"value": sma(f.series(source), period)}


@_register("ema", "지수이동평균(EMA)", "trend", ["value"], [P(default=20), SRC], overlay=True)
def _ema(f, period, source):
    return {"value": ema(f.series(source), period)}


@_register("wma", "가중이동평균(WMA)", "trend", ["value"], [P(default=20), SRC], overlay=True)
def _wma(f, period, source):
    return {"value": wma(f.series(source), period)}


@_register("hma", "헐 이동평균(HMA)", "trend", ["value"], [P(default=20, lo=2), SRC], overlay=True)
def _hma(f, period, source):
    x = f.series(source)
    raw = 2.0 * wma(x, max(period // 2, 1)) - wma(x, period)
    return {"value": wma(raw, max(int(math.sqrt(period)), 1))}


@_register("vwma", "거래량가중이동평균(VWMA)", "trend", ["value"], [P(default=20), SRC], overlay=True)
def _vwma(f, period, source):
    x = f.series(source)
    num = (x * f.volume).rolling(period, min_periods=period).sum()
    den = f.volume.rolling(period, min_periods=period).sum()
    return {"value": _div(num, den)}


@_register(
    "macd", "MACD", "trend", ["macd", "signal", "hist"],
    [P("fast", 12, 2, 200, "단기 EMA"), P("slow", 26, 3, 400, "장기 EMA"), P("signal", 9, 1, 100, "시그널 EMA"), SRC],
    desc="macd=단기EMA-장기EMA, signal=macd의 EMA, hist=macd-signal",
)
def _macd(f, fast, slow, signal, source):
    x = f.series(source)
    line = ema(x, fast) - ema(x, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return {"macd": line, "signal": sig, "hist": line - sig}


@_register(
    "adx", "ADX / DMI", "trend", ["adx", "plus_di", "minus_di"], [P(default=14)],
    desc="추세 강도(adx)와 방향(+DI/-DI)",
)
def _adx(f, period):
    up = f.high.diff()
    dn = -f.low.diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0))
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0))
    atr = atr_series(f, period)
    plus_di = pd.Series(100.0 * _div(rma(plus_dm, period), atr))
    minus_di = pd.Series(100.0 * _div(rma(minus_dm, period), atr))
    dx = pd.Series(100.0 * _div((plus_di - minus_di).abs(), plus_di + minus_di))
    return {"adx": rma(dx, period), "plus_di": plus_di, "minus_di": minus_di}


@_register(
    "supertrend", "슈퍼트렌드", "trend", ["line", "direction"],
    [P(default=10), PF("mult", 3.0, 0.5, 10.0, "ATR 배수")], overlay=True,
    desc="direction: 상승 추세 1, 하락 추세 -1",
)
def _supertrend(f, period, mult):
    atr = atr_series(f, period).to_numpy()
    hl2 = f.series("hl2").to_numpy()
    close = f.close.to_numpy()
    n = f.n
    line = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    fu = fl = np.nan
    d = 1
    for i in range(n):
        if np.isnan(atr[i]):
            continue
        bu = hl2[i] + mult * atr[i]
        bl = hl2[i] - mult * atr[i]
        if np.isnan(fu):
            fu, fl = bu, bl
            d = 1 if close[i] >= hl2[i] else -1
        else:
            prev_close = close[i - 1]
            fu = bu if (bu < fu or prev_close > fu) else fu
            fl = bl if (bl > fl or prev_close < fl) else fl
            if d == 1 and close[i] < fl:
                d = -1
            elif d == -1 and close[i] > fu:
                d = 1
        direction[i] = d
        line[i] = fl if d == 1 else fu
    return {"line": line, "direction": direction}


@_register(
    "psar", "파라볼릭 SAR", "trend", ["value", "direction"],
    [PF("step", 0.02, 0.001, 0.2, "가속 계수 증가폭"), PF("max_step", 0.2, 0.01, 1.0, "가속 계수 최대")],
    overlay=True, desc="direction: 상승 1, 하락 -1",
)
def _psar(f, step, max_step):
    high = f.high.to_numpy()
    low = f.low.to_numpy()
    n = f.n
    sar = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    if n < 2:
        return {"value": sar, "direction": direction}
    up = high[1] >= high[0]
    ep = high[1] if up else low[1]
    cur = low[0] if up else high[0]
    af = step
    sar[1] = cur
    direction[1] = 1 if up else -1
    for i in range(2, n):
        cur = cur + af * (ep - cur)
        if up:
            cur = min(cur, low[i - 1], low[i - 2])
            if low[i] < cur:
                up, cur, ep, af = False, ep, low[i], step
            elif high[i] > ep:
                ep, af = high[i], min(af + step, max_step)
        else:
            cur = max(cur, high[i - 1], high[i - 2])
            if high[i] > cur:
                up, cur, ep, af = True, ep, high[i], step
            elif low[i] < ep:
                ep, af = low[i], min(af + step, max_step)
        sar[i] = cur
        direction[i] = 1 if up else -1
    return {"value": sar, "direction": direction}


@_register(
    "ichimoku", "일목균형표", "trend",
    ["tenkan", "kijun", "span_a", "span_b", "cloud_top", "cloud_bottom"],
    [P("tenkan", 9, 2, 100, "전환선"), P("kijun", 26, 2, 200, "기준선"), P("senkou", 52, 2, 400, "선행스팬B")],
    overlay=True,
    desc="span_a/span_b는 현재 봉 위치의 구름 값(기준선 기간만큼 과거 값에서 계산, 미래 참조 없음)",
)
def _ichimoku(f, tenkan, kijun, senkou):
    def mid(n):
        return (f.high.rolling(n, min_periods=n).max() + f.low.rolling(n, min_periods=n).min()) / 2.0

    t = mid(tenkan)
    k = mid(kijun)
    a = ((t + k) / 2.0).shift(kijun)
    b = mid(senkou).shift(kijun)
    return {
        "tenkan": t, "kijun": k, "span_a": a, "span_b": b,
        "cloud_top": np.fmax(a, b).where(a.notna() & b.notna()),
        "cloud_bottom": np.fmin(a, b).where(a.notna() & b.notna()),
    }


@_register("aroon", "아룬", "trend", ["osc", "up", "down"], [P(default=25, lo=2)],
           desc="up/down: 최근 고가·저가 이후 경과 비율(0~100), osc=up-down")
def _aroon(f, period):
    n = f.n
    up = np.full(n, np.nan)
    down = np.full(n, np.nan)
    if n > period:
        hw = np.lib.stride_tricks.sliding_window_view(f.high.to_numpy(), period + 1)
        lw = np.lib.stride_tricks.sliding_window_view(f.low.to_numpy(), period + 1)
        # 동률이면 가장 최근 봉 기준
        since_high = np.argmax(hw[:, ::-1], axis=1)
        since_low = np.argmin(lw[:, ::-1], axis=1)
        up[period:] = 100.0 * (period - since_high) / period
        down[period:] = 100.0 * (period - since_low) / period
    return {"osc": up - down, "up": up, "down": down}


# ---------------------------------------------------------------------------
# 모멘텀
# ---------------------------------------------------------------------------
def _rsi(x: pd.Series, period: int) -> pd.Series:
    delta = x.diff()
    gain = rma(delta.clip(lower=0.0), period)
    loss = rma((-delta).clip(lower=0.0), period)
    rs = _div(gain, loss)
    out = 100.0 - 100.0 / (1.0 + rs)
    out = np.where((loss.to_numpy() == 0) & gain.notna().to_numpy(), 100.0, out)
    return pd.Series(out)


@_register("rsi", "RSI", "momentum", ["value"], [P(default=14, lo=2), SRC], desc="0~100. 통상 30 이하 과매도, 70 이상 과매수")
def _rsi_ind(f, period, source):
    return {"value": _rsi(f.series(source), period)}


@_register(
    "stoch", "스토캐스틱", "momentum", ["k", "d"],
    [P("k", 14, 1, 200, "%K 기간"), P("smooth", 3, 1, 50, "%K 평활"), P("d", 3, 1, 50, "%D 기간")],
    desc="0~100. 20 이하 과매도, 80 이상 과매수",
)
def _stoch(f, k, smooth, d):
    ll = f.low.rolling(k, min_periods=k).min()
    hh = f.high.rolling(k, min_periods=k).max()
    raw = pd.Series(100.0 * _div(f.close - ll, hh - ll))
    slow_k = sma(raw, smooth)
    return {"k": slow_k, "d": sma(slow_k, d)}


@_register(
    "stochrsi", "스토캐스틱 RSI", "momentum", ["k", "d"],
    [P("rsi_period", 14, 2, 200, "RSI 기간"), P("stoch_period", 14, 2, 200, "스토캐스틱 기간"),
     P("k", 3, 1, 50, "%K 평활"), P("d", 3, 1, 50, "%D 기간")],
)
def _stochrsi(f, rsi_period, stoch_period, k, d):
    r = _rsi(f.close, rsi_period)
    ll = r.rolling(stoch_period, min_periods=stoch_period).min()
    hh = r.rolling(stoch_period, min_periods=stoch_period).max()
    raw = pd.Series(100.0 * _div(r - ll, hh - ll))
    kk = sma(raw, k)
    return {"k": kk, "d": sma(kk, d)}


@_register("cci", "CCI", "momentum", ["value"], [P(default=20, lo=2)], desc="±100 밖이면 과열/침체")
def _cci(f, period):
    tp = f.series("hlc3")
    arr = tp.to_numpy()
    out = np.full(f.n, np.nan)
    if f.n >= period:
        win = np.lib.stride_tricks.sliding_window_view(arr, period)
        mean = win.mean(axis=1)
        mad = np.abs(win - mean[:, None]).mean(axis=1)
        out[period - 1 :] = _div(arr[period - 1 :] - mean, 0.015 * mad)
    return {"value": out}


@_register("willr", "윌리엄스 %R", "momentum", ["value"], [P(default=14)], desc="-100~0. -80 이하 과매도")
def _willr(f, period):
    hh = f.high.rolling(period, min_periods=period).max()
    ll = f.low.rolling(period, min_periods=period).min()
    return {"value": -100.0 * _div(hh - f.close, hh - ll)}


@_register("roc", "변화율(ROC)", "momentum", ["value"], [P(default=12), SRC], desc="N봉 전 대비 변화율(%)")
def _roc(f, period, source):
    x = f.series(source)
    return {"value": (_div(x, x.shift(period)) - 1.0) * 100.0}


@_register("mom", "모멘텀", "momentum", ["value"], [P(default=10), SRC], desc="N봉 전 대비 차이")
def _mom(f, period, source):
    x = f.series(source)
    return {"value": x - x.shift(period)}


@_register("mfi", "MFI", "momentum", ["value"], [P(default=14, lo=2)], desc="거래량 반영 RSI. 20 이하 과매도, 80 이상 과매수")
def _mfi(f, period):
    tp = f.series("hlc3")
    flow = tp * f.volume
    delta = tp.diff()
    pos = flow.where(delta > 0, 0.0).rolling(period, min_periods=period).sum()
    neg = flow.where(delta < 0, 0.0).rolling(period, min_periods=period).sum()
    ratio = _div(pos, neg)
    out = 100.0 - 100.0 / (1.0 + ratio)
    out = np.where((neg.to_numpy() == 0) & pos.notna().to_numpy(), 100.0, out)
    out[:period] = np.nan
    return {"value": out}


@_register("disparity", "이격도", "momentum", ["value"], [P(default=20), SRC], desc="가격/이동평균×100. 100보다 크면 평균 위")
def _disparity(f, period, source):
    x = f.series(source)
    return {"value": 100.0 * _div(x, sma(x, period))}


@_register("zscore", "Z-스코어", "momentum", ["value"], [P(default=20, lo=2), SRC], desc="(값-평균)/표준편차")
def _zscore(f, period, source):
    x = f.series(source)
    return {"value": _div(x - sma(x, period), x.rolling(period, min_periods=period).std(ddof=0))}


# ---------------------------------------------------------------------------
# 변동성
# ---------------------------------------------------------------------------
@_register(
    "bbands", "볼린저 밴드", "volatility", ["middle", "upper", "lower", "pctb", "bandwidth"],
    [P(default=20, lo=2), PF("mult", 2.0, 0.1, 10.0, "표준편차 배수"), SRC], overlay=True,
    desc="pctb=(가격-하단)/(상단-하단), bandwidth=(상단-하단)/중심×100",
)
def _bbands(f, period, mult, source):
    x = f.series(source)
    mid = sma(x, period)
    sd = x.rolling(period, min_periods=period).std(ddof=0)
    upper = mid + mult * sd
    lower = mid - mult * sd
    return {
        "middle": mid, "upper": upper, "lower": lower,
        "pctb": _div(x - lower, upper - lower),
        "bandwidth": 100.0 * _div(upper - lower, mid),
    }


@_register("atr", "ATR", "volatility", ["value"], [P(default=14)], desc="평균 실질 변동폭(가격 단위)")
def _atr(f, period):
    return {"value": atr_series(f, period)}


@_register("natr", "ATR 비율(%)", "volatility", ["value"], [P(default=14)], desc="ATR/종가×100")
def _natr(f, period):
    return {"value": 100.0 * _div(atr_series(f, period), f.close)}


@_register(
    "keltner", "켈트너 채널", "volatility", ["middle", "upper", "lower"],
    [P(default=20), PF("mult", 2.0, 0.1, 10.0, "ATR 배수"), P("atr_period", 10, 1, 200, "ATR 기간")], overlay=True,
)
def _keltner(f, period, mult, atr_period):
    mid = ema(f.close, period)
    band = mult * atr_series(f, atr_period)
    return {"middle": mid, "upper": mid + band, "lower": mid - band}


@_register(
    "donchian", "돈키언 채널", "volatility", ["middle", "upper", "lower"], [P(default=20)], overlay=True,
    desc="현재 봉 포함 N봉 최고가/최저가. 돌파 판정은 offset 1(직전 봉 채널)과 비교할 것",
)
def _donchian(f, period):
    upper = f.high.rolling(period, min_periods=period).max()
    lower = f.low.rolling(period, min_periods=period).min()
    return {"middle": (upper + lower) / 2.0, "upper": upper, "lower": lower}


@_register(
    "envelope", "엔벨로프", "volatility", ["middle", "upper", "lower"],
    [P(default=20), PF("pct", 5.0, 0.1, 50.0, "밴드 폭(%)"), SRC], overlay=True,
)
def _envelope(f, period, pct, source):
    mid = sma(f.series(source), period)
    return {"middle": mid, "upper": mid * (1 + pct / 100.0), "lower": mid * (1 - pct / 100.0)}


@_register("stddev", "표준편차", "volatility", ["value"], [P(default=20, lo=2), SRC])
def _stddev(f, period, source):
    return {"value": f.series(source).rolling(period, min_periods=period).std(ddof=0)}


# ---------------------------------------------------------------------------
# 거래량
# ---------------------------------------------------------------------------
@_register("obv", "OBV", "volume", ["value"], [], desc="누적 거래량. 절대값보다 기울기·이동평균과의 관계를 볼 것")
def _obv(f):
    sign = np.sign(f.close.diff().fillna(0.0))
    return {"value": (sign * f.volume).cumsum()}


@_register("vma", "거래량 이동평균", "volume", ["value"], [P(default=20)])
def _vma(f, period):
    return {"value": sma(f.volume, period)}


@_register("volume_ratio", "거래량 비율", "volume", ["value"], [P(default=20)],
           desc="현재 거래량 / 직전 N봉 평균 거래량. 2면 평소의 2배")
def _volume_ratio(f, period):
    return {"value": _div(f.volume, sma(f.volume, period).shift(1))}


@_register("cmf", "CMF", "volume", ["value"], [P(default=20)], desc="차이킨 자금 흐름(-1~1)")
def _cmf(f, period):
    mult = pd.Series(_div((f.close - f.low) - (f.high - f.close), f.high - f.low)).fillna(0.0)
    num = (mult * f.volume).rolling(period, min_periods=period).sum()
    den = f.volume.rolling(period, min_periods=period).sum()
    return {"value": _div(num, den)}


@_register("vwap", "VWAP", "volume", ["value"], [P(default=0, lo=0, desc="기간. 0이면 당일 누적(세션 VWAP)")],
           overlay=True)
def _vwap(f, period):
    tp = f.series("hlc3")
    pv = tp * f.volume
    if period > 0:
        num = pv.rolling(period, min_periods=period).sum()
        den = f.volume.rolling(period, min_periods=period).sum()
    else:
        day = pd.Series(f.day)
        num = pv.groupby(day).cumsum()
        den = f.volume.groupby(day).cumsum()
    return {"value": _div(num, den)}


# ---------------------------------------------------------------------------
# 가격 기반
# ---------------------------------------------------------------------------
@_register("highest", "N봉 최고값", "price", ["value"], [P(default=20), Param("source", "high", "source")],
           overlay=True, desc="현재 봉 포함. 돌파 판정은 offset 1과 비교")
def _highest(f, period, source):
    return {"value": f.series(source).rolling(period, min_periods=period).max()}


@_register("lowest", "N봉 최저값", "price", ["value"], [P(default=20), Param("source", "low", "source")],
           overlay=True, desc="현재 봉 포함. 이탈 판정은 offset 1과 비교")
def _lowest(f, period, source):
    return {"value": f.series(source).rolling(period, min_periods=period).min()}


def _day_stats(f: Frame) -> pd.DataFrame:
    df = pd.DataFrame({"day": f.day, "open": f.open, "high": f.high, "low": f.low, "close": f.close})
    daily = df.groupby("day", sort=True).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last")
    )
    prev = daily.shift(1)
    return pd.DataFrame(
        {
            "day_open": daily["open"].reindex(f.day).to_numpy(),
            "prev_high": prev["high"].reindex(f.day).to_numpy(),
            "prev_low": prev["low"].reindex(f.day).to_numpy(),
            "prev_close": prev["close"].reindex(f.day).to_numpy(),
        }
    )


@_register(
    "prevday", "전일 시세", "price", ["close", "high", "low", "range", "day_open"], [], overlay=True,
    desc="전일 종가·고가·저가·변동폭(고가-저가)과 당일 시가. 분봉 전략에서 일 단위 기준선으로 사용",
)
def _prevday(f):
    s = _day_stats(f)
    return {
        "close": s["prev_close"], "high": s["prev_high"], "low": s["prev_low"],
        "range": s["prev_high"] - s["prev_low"], "day_open": s["day_open"],
    }


@_register(
    "vbreak", "변동성 돌파 목표가", "price", ["target"], [PF("k", 0.5, 0.05, 2.0, "전일 변동폭 반영 비율")],
    overlay=True, desc="당일 시가 + k × (전일 고가 - 전일 저가). 분봉에서 종가가 target을 넘으면 돌파",
)
def _vbreak(f, k):
    s = _day_stats(f)
    return {"target": s["day_open"] + k * (s["prev_high"] - s["prev_low"])}


def catalog() -> list[dict]:
    return [ind.to_dict() for ind in REGISTRY.values()]
