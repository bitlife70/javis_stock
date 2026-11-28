"""전략 → 진입/청산 신호 계산.

`compile_strategy`는 캔들 DataFrame에 대해 지표를 계산하고 조건 트리를 평가해
봉마다의 진입·청산 불리언 배열을 만든다. 백테스터와 실시간 엔진이 같은 함수를 쓴다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from javis.indicators import REGISTRY, Frame, IndicatorError, atr_series, resolve_params
from javis.strategy.schema import (
    Cond,
    Node,
    Operand,
    StrategyError,
    StrategySpec,
    check_strategy,
)


@dataclass
class ResolvedRisk:
    position_size_pct: float
    max_positions: int
    stop_loss_pct: float | None
    take_profit_pct: float | None
    trailing_stop_pct: float | None
    atr_stop_mult: float | None
    atr_period: int
    max_holding_bars: int | None
    cooldown_bars: int


@dataclass
class Compiled:
    entry: np.ndarray  # bool
    exit: np.ndarray  # bool
    frame: Frame
    risk: ResolvedRisk
    params: dict[str, float]
    atr: np.ndarray | None  # ATR 손절용


def _num(value, params: dict, what: str) -> float:
    if isinstance(value, str):
        name = value[1:]
        if not value.startswith("$") or name not in params:
            raise StrategyError(f"{what}: 정의되지 않은 파라미터 {value}")
        return float(params[name])
    return float(value)


def _shift(arr: np.ndarray, k: int) -> np.ndarray:
    if k <= 0:
        return arr
    out = np.full(len(arr), np.nan)
    if k < len(arr):
        out[k:] = arr[:-k]
    return out


def _rolling_all(mask: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return mask
    c = np.cumsum(mask.astype(np.int64))
    total = c.copy()
    total[n:] = c[n:] - c[:-n]
    return total >= n


def _rolling_any(mask: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return mask
    c = np.cumsum(mask.astype(np.int64))
    total = c.copy()
    total[n:] = c[n:] - c[:-n]
    return total > 0


class _Evaluator:
    def __init__(self, frame: Frame, params: dict):
        self.frame = frame
        self.params = params
        self.n = frame.n

    def operand(self, o: Operand) -> np.ndarray:
        mul = _num(o.mul, self.params, "mul")
        add = _num(o.add, self.params, "add")
        if o.ref is not None:
            arr = _shift(self.frame.series(o.ref).to_numpy(dtype=np.float64), o.offset)
        else:
            arr = np.full(self.n, _num(o.value, self.params, "value"))
        if mul != 1.0:
            arr = arr * mul
        if add != 0.0:
            arr = arr + add
        return arr

    def cond(self, c: Cond) -> np.ndarray:
        a = self.operand(c.left)
        with np.errstate(invalid="ignore"):
            if c.op in ("rising", "falling"):
                bars = int(round(_num(c.bars, self.params, "bars")))
                prev = _shift(a, max(bars, 1))
                res = a > prev if c.op == "rising" else a < prev
            else:
                b = self.operand(c.right)  # type: ignore[arg-type]
                valid = ~(np.isnan(a) | np.isnan(b))
                if c.op == ">":
                    res = a > b
                elif c.op == ">=":
                    res = a >= b
                elif c.op == "<":
                    res = a < b
                elif c.op == "<=":
                    res = a <= b
                elif c.op == "==":
                    res = a == b
                elif c.op == "!=":
                    res = a != b
                else:
                    pa, pb = _shift(a, 1), _shift(b, 1)
                    valid &= ~(np.isnan(pa) | np.isnan(pb))
                    res = (a > b) & (pa <= pb) if c.op == "crosses_above" else (a < b) & (pa >= pb)
                res = res & valid
        res = np.asarray(res, dtype=bool)
        res = _rolling_all(res, c.for_bars)
        return _rolling_any(res, c.within)

    def node(self, node: Node) -> np.ndarray:
        if isinstance(node, Cond):
            return self.cond(node)
        parts = [self.node(child) for child in node.children]
        if node.kind == "not":
            return ~parts[0]
        if node.kind == "all":
            return np.logical_and.reduce(parts)
        return np.logical_or.reduce(parts)


def resolve_risk(spec: StrategySpec, params: dict) -> ResolvedRisk:
    r = spec.risk

    def opt(value, what):
        return None if value is None else _num(value, params, what)

    size = _num(r.position_size_pct, params, "risk.position_size_pct")
    if not 0 < size <= 100:
        raise StrategyError(f"risk.position_size_pct={size} 는 0 초과 100 이하여야 합니다")
    hold = opt(r.max_holding_bars, "risk.max_holding_bars")
    out = ResolvedRisk(
        position_size_pct=size,
        max_positions=r.max_positions,
        stop_loss_pct=opt(r.stop_loss_pct, "risk.stop_loss_pct"),
        take_profit_pct=opt(r.take_profit_pct, "risk.take_profit_pct"),
        trailing_stop_pct=opt(r.trailing_stop_pct, "risk.trailing_stop_pct"),
        atr_stop_mult=opt(r.atr_stop_mult, "risk.atr_stop_mult"),
        atr_period=r.atr_period,
        max_holding_bars=None if hold is None else max(int(round(hold)), 1),
        cooldown_bars=r.cooldown_bars,
    )
    for key in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "atr_stop_mult"):
        value = getattr(out, key)
        if value is not None and value <= 0:
            raise StrategyError(f"risk.{key}={value} 는 0보다 커야 합니다")
    for key in ("stop_loss_pct", "trailing_stop_pct"):
        value = getattr(out, key)
        if value is not None and value >= 100:
            raise StrategyError(f"risk.{key}={value} 는 100보다 작아야 합니다")
    return out


def build_frame(spec: StrategySpec, params: dict, df: pd.DataFrame) -> Frame:
    """캔들에 전략의 지표를 모두 계산해 붙인 Frame."""
    frame = Frame(df)
    for ind in spec.indicators:
        meta = REGISTRY[ind.type]
        raw = {}
        for key, value in ind.params.items():
            kind = next((p.kind for p in meta.params if p.name == key), None)
            raw[key] = value if kind == "source" else _num(value, params, f"{ind.id}.{key}")
        try:
            outputs = meta.fn(frame, **resolve_params(meta, raw))
        except IndicatorError as e:
            raise StrategyError(f"지표 '{ind.id}': {e}") from None
        for name in meta.outputs:
            frame.add(f"{ind.id}.{name}", outputs[name])
        frame.add(ind.id, outputs[meta.outputs[0]])
    return frame


def compile_strategy(
    spec: StrategySpec, df: pd.DataFrame, params: dict | None = None, trees: tuple | None = None
) -> Compiled:
    entry_tree, exit_tree = trees if trees is not None else check_strategy(spec)
    resolved = spec.resolve_params(params)
    risk = resolve_risk(spec, resolved)
    frame = build_frame(spec, resolved, df)
    ev = _Evaluator(frame, resolved)
    entry = ev.node(entry_tree)
    exit_ = ev.node(exit_tree) if exit_tree is not None else np.zeros(frame.n, dtype=bool)
    atr = atr_series(frame, risk.atr_period).to_numpy() if risk.atr_stop_mult is not None else None
    return Compiled(entry=entry, exit=exit_, frame=frame, risk=risk, params=resolved, atr=atr)


def warmup_bars(spec: StrategySpec, params: dict | None = None) -> int:
    """지표가 안정되는 데 필요한 봉 수의 넉넉한 추정치."""
    resolved = spec.resolve_params(params)
    longest = spec.risk.atr_period
    for ind in spec.indicators:
        for value in ind.params.values():
            try:
                v = _num(value, resolved, "") if not (isinstance(value, str) and not value.startswith("$")) else 0
            except StrategyError:
                v = 0
            if v == int(v) and v > longest:
                longest = int(v)
    return int(min(max(longest * 3 + 60, 150), 2500))


def _sample_frame(n: int = 400) -> pd.DataFrame:
    """검증용 임의 캔들."""
    rng = np.random.default_rng(12345)
    close = 10_000 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, n)))
    idx = np.arange(n)
    return pd.DataFrame(
        {
            "ts": 1_700_000_000 + idx * 3600,
            "open": open_, "high": high, "low": low, "close": close,
            "volume": rng.uniform(100, 1000, n),
            "day": idx // 24,
            "bar_in_day": idx % 24,
        }
    )


def validate_strategy(spec: StrategySpec) -> None:
    """전체 검증: 구조 검사 + 기본값/최소/최대 파라미터로 실제 계산까지 해 본다."""
    trees = check_strategy(spec)
    df = _sample_frame()
    errors: list[str] = []
    combos = {"기본값": spec.default_params()}
    if spec.params:
        combos["최소값"] = {k: (int(round(p.min)) if p.type == "int" else p.min) for k, p in spec.params.items()}
        combos["최대값"] = {k: (int(round(p.max)) if p.type == "int" else p.max) for k, p in spec.params.items()}
    for label, params in combos.items():
        try:
            compiled = compile_strategy(spec, df, params, trees)
            if len(compiled.entry) != len(df):
                errors.append(f"{label} 파라미터: 신호 길이 불일치")
        except StrategyError as e:
            errors.extend(f"{label} 파라미터에서 {msg}" for msg in e.errors)
        except Exception as e:  # noqa: BLE001 - 지표 계산 중 예기치 못한 오류도 사용자에게 보여 준다
            errors.append(f"{label} 파라미터에서 계산 오류: {type(e).__name__}: {e}")
    if errors:
        raise StrategyError(list(dict.fromkeys(errors)))


def snapshot(spec: StrategySpec, compiled: Compiled, i: int = -1) -> dict[str, float | None]:
    """i번째 봉의 가격·지표 값 (매매 근거 기록용)."""
    out: dict[str, float | None] = {}
    names = ["close"]
    for ind in spec.indicators:
        meta = REGISTRY[ind.type]
        if len(meta.outputs) == 1:
            names.append(ind.id)
        else:
            names.extend(f"{ind.id}.{o}" for o in meta.outputs)
    for name in names:
        v = float(compiled.frame.series(name).iloc[i])
        out[name] = None if math.isnan(v) else round(v, 6)
    return out
