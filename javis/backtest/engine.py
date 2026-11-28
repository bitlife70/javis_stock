"""포트폴리오 백테스터.

여러 종목을 하나의 자본으로 운용하는 상황을 시뮬레이션한다. 실시간 엔진과 같은 규칙을 쓴다.

  - 신호는 봉 마감 시점에 평가하고 **다음 봉 시가**에 체결한다(미래 참조 방지).
  - 손절·익절·추적손절은 봉 중 고가/저가로 판정한다. 갭으로 손절가를 건너뛰면 시가에 체결,
    한 봉에서 손절과 익절이 모두 걸리면 손절이 먼저 난 것으로 본다(보수적 가정).
  - 수수료·거래세·슬리피지·호가단위·주문 수량 단위를 반영한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from javis.backtest.metrics import compute_metrics
from javis.brokers.rules import MarketRules
from javis.strategy.compiler import ResolvedRisk, compile_strategy
from javis.strategy.schema import StrategySpec, check_strategy


@dataclass
class _Series:
    symbol: str
    ts: np.ndarray
    open: list
    high: list
    low: list
    close: list
    entry: list
    exit: list
    atr: list | None
    close_arr: np.ndarray


@dataclass
class Prepared:
    """신호까지 계산해 둔 백테스트 입력. 같은 파라미터로 구간만 바꿔 여러 번 돌릴 때 재사용한다."""

    spec: StrategySpec
    params: dict
    risk: ResolvedRisk
    rules: MarketRules
    series: list[_Series]


@dataclass
class BacktestResult:
    metrics: dict
    equity: list  # [[ts, 평가금액], ...]
    benchmark: list  # 동일가중 단순 보유
    trades: list[dict]
    per_symbol: dict
    meta: dict = field(default_factory=dict)

    def to_dict(self, max_trades: int = 300) -> dict:
        return {
            "metrics": self.metrics,
            "equity": self.equity,
            "benchmark": self.benchmark,
            "trades": self.trades[-max_trades:],
            "per_symbol": self.per_symbol,
            "meta": self.meta,
        }


def prepare(
    spec: StrategySpec, data: dict[str, pd.DataFrame], rules: MarketRules, params: dict | None = None
) -> Prepared:
    trees = check_strategy(spec)
    series: list[_Series] = []
    risk = None
    resolved = spec.resolve_params(params)
    for symbol, df in data.items():
        if len(df) < 2:
            continue
        compiled = compile_strategy(spec, df, params, trees)
        risk = compiled.risk
        series.append(
            _Series(
                symbol=symbol,
                ts=df["ts"].to_numpy(dtype=np.int64),
                open=df["open"].tolist(),
                high=df["high"].tolist(),
                low=df["low"].tolist(),
                close=df["close"].tolist(),
                entry=compiled.entry.tolist(),
                exit=compiled.exit.tolist(),
                atr=None if compiled.atr is None else compiled.atr.tolist(),
                close_arr=df["close"].to_numpy(dtype=np.float64),
            )
        )
    if risk is None:
        from javis.strategy.compiler import resolve_risk

        risk = resolve_risk(spec, resolved)
    return Prepared(spec=spec, params=resolved, risk=risk, rules=rules, series=series)


def _downsample(ts: np.ndarray, values: np.ndarray, points: int) -> list:
    n = len(ts)
    if n == 0:
        return []
    idx = np.arange(n) if n <= points else np.unique(np.linspace(0, n - 1, points).round().astype(int))
    return [[int(ts[i]), round(float(values[i]), 2)] for i in idx]


def simulate(
    prep: Prepared,
    capital: float = 10_000_000,
    start_ts: int | None = None,
    end_ts: int | None = None,
    equity_points: int = 400,
) -> BacktestResult:
    rules, risk = prep.rules, prep.risk
    fee, tax = rules.fee_rate, rules.sell_tax_rate
    slip = rules.slippage_bps / 10_000.0
    series = prep.series
    S = len(series)

    masks = []
    for s in series:
        m = np.ones(len(s.ts), dtype=bool)
        if start_ts is not None:
            m &= s.ts >= start_ts
        if end_ts is not None:
            m &= s.ts <= end_ts
        masks.append(m)
    stamps = [s.ts[m] for s, m in zip(series, masks)]
    timeline = np.unique(np.concatenate(stamps)) if stamps else np.empty(0, dtype=np.int64)
    T = len(timeline)
    empty_meta = {"symbols": [s.symbol for s in series], "params": prep.params, "bars": int(T), "capital": capital}
    if T < 2:
        metrics = compute_metrics(timeline, np.full(T, capital), [], capital, rules.calendar.days_per_year, 0.0, 0.0, None)
        return BacktestResult(metrics, [], [], [], {}, empty_meta)

    bar_at: list[list[int]] = []
    for s, m in zip(series, masks):
        arr = np.full(T, -1, dtype=np.int64)
        arr[np.searchsorted(timeline, s.ts[m])] = np.flatnonzero(m)
        bar_at.append(arr.tolist())

    size_frac = risk.position_size_pct / 100.0
    max_pos = risk.max_positions
    sl = risk.stop_loss_pct
    tp = risk.take_profit_pct
    trail = None if risk.trailing_stop_pct is None else risk.trailing_stop_pct / 100.0
    atr_mult = risk.atr_stop_mult
    max_hold = risk.max_holding_bars
    cooldown = risk.cooldown_bars

    cash = float(capital)
    fees_paid = 0.0
    positions: dict[int, dict] = {}
    pend_entry = [False] * S
    pend_exit: list[str | None] = [None] * S
    since_exit = [10**9] * S
    last_close: list[float] = [0.0] * S
    equity = np.empty(T)
    equity_prev = float(capital)
    exposed = 0
    trades: list[dict] = []
    n_pending = 0
    ts_list = timeline.tolist()

    def close_position(s: int, raw_price: float, reason: str, t: int) -> None:
        nonlocal cash, fees_paid
        p = positions.pop(s)
        price = rules.round_price(raw_price * (1.0 - slip), "down")
        gross = p["qty"] * price
        cost_out = gross * (fee + tax)
        cash += gross - cost_out
        fees_paid += cost_out
        pnl = gross - cost_out - p["cost"]
        since_exit[s] = 0
        trades.append(
            {
                "symbol": series[s].symbol,
                "entry_ts": p["entry_ts"],
                "entry_price": p["entry_price"],
                "exit_ts": ts_list[t],
                "exit_price": price,
                "qty": p["qty"],
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl / p["cost"] * 100.0, 3),
                "bars": p["bars"],
                "reason": reason,
            }
        )

    for t in range(T):
        if n_pending:
            # (a) 청산 주문을 시가에 체결
            for s in range(S):
                if pend_exit[s] is not None:
                    i = bar_at[s][t]
                    if i < 0:
                        continue
                    reason, pend_exit[s] = pend_exit[s], None
                    n_pending -= 1
                    if s in positions:
                        close_position(s, series[s].open[i], reason, t)
            # (b) 진입 주문을 시가에 체결
            for s in range(S):
                if pend_entry[s]:
                    i = bar_at[s][t]
                    if i < 0:
                        continue
                    pend_entry[s] = False
                    n_pending -= 1
                    if s in positions or len(positions) >= max_pos:
                        continue
                    ser = series[s]
                    price = rules.round_price(ser.open[i] * (1.0 + slip), "up")
                    budget = min(equity_prev * size_frac, cash)
                    qty = rules.round_qty(budget / (price * (1.0 + fee)))
                    amount = qty * price
                    if qty <= 0 or amount < rules.min_order_krw:
                        continue
                    buy_fee = amount * fee
                    cash -= amount + buy_fee
                    fees_paid += buy_fee
                    stop = price * (1.0 - sl / 100.0) if sl is not None else 0.0
                    if atr_mult is not None and ser.atr is not None and i > 0:
                        a = ser.atr[i - 1]
                        if a == a:  # NaN 아님
                            stop = max(stop, price - atr_mult * a)
                    positions[s] = {
                        "qty": qty, "cost": amount + buy_fee, "entry_price": price, "entry_ts": ts_list[t],
                        "stop": stop, "take": price * (1.0 + tp / 100.0) if tp is not None else 0.0,
                        "highest": price, "bars": 0,
                    }

        # (c) 봉 중 손절·익절·추적손절
        if positions:
            exposed += 1
            for s in list(positions):
                i = bar_at[s][t]
                if i < 0:
                    continue
                p = positions[s]
                ser = series[s]
                stop = p["stop"]
                reason = "stop_loss"
                if trail is not None:
                    tstop = p["highest"] * (1.0 - trail)
                    if tstop > stop:
                        stop, reason = tstop, "trailing_stop"
                o_, h_, l_ = ser.open[i], ser.high[i], ser.low[i]
                if stop > 0 and l_ <= stop:
                    close_position(s, min(o_, stop), reason, t)
                elif p["take"] > 0 and h_ >= p["take"]:
                    close_position(s, max(o_, p["take"]), "take_profit", t)
                elif h_ > p["highest"]:
                    p["highest"] = h_

        # (d) 봉 마감: 신호 평가 → 다음 봉 시가 주문
        for s in range(S):
            i = bar_at[s][t]
            if i < 0:
                continue
            ser = series[s]
            last_close[s] = ser.close[i]
            p = positions.get(s)
            if p is not None:
                p["bars"] += 1
                if pend_exit[s] is None:
                    if ser.exit[i]:
                        pend_exit[s] = "exit_signal"
                        n_pending += 1
                    elif max_hold is not None and p["bars"] >= max_hold:
                        pend_exit[s] = "time_exit"
                        n_pending += 1
            else:
                since_exit[s] += 1
                if ser.entry[i] and not ser.exit[i] and not pend_entry[s] and since_exit[s] > cooldown:
                    pend_entry[s] = True
                    n_pending += 1

        # (e) 평가금액
        value = cash
        for s, p in positions.items():
            value += p["qty"] * last_close[s]
        equity[t] = value
        equity_prev = value

    # 남은 포지션은 마지막 종가로 정리해 거래 통계에 포함한다.
    for s in list(positions):
        close_position(s, last_close[s], "end", T - 1)
    equity[-1] = cash

    # 벤치마크: 동일가중 단순 보유
    bench = np.zeros(T)
    used = 0
    for s, arr in zip(series, bar_at):
        idx = np.array(arr)
        have = idx >= 0
        if not have.any():
            continue
        filled = np.where(have, idx, 0)
        pos = np.maximum.accumulate(np.where(have, np.arange(T), -1))
        first = int(np.argmax(have))
        pos = np.where(pos < 0, first, pos)
        closes = s.close_arr[filled[pos]]
        bench += closes / closes[first]
        used += 1
    bench = bench / used * capital if used else np.full(T, capital)
    bench_ret = (bench[-1] / capital - 1.0) * 100.0 if used else None

    metrics = compute_metrics(
        timeline, equity, trades, capital, rules.calendar.days_per_year,
        exposed / T * 100.0, fees_paid, bench_ret,
    )
    per_symbol: dict[str, dict] = {}
    for tr in trades:
        d = per_symbol.setdefault(tr["symbol"], {"trades": 0, "wins": 0, "pnl": 0.0})
        d["trades"] += 1
        d["wins"] += tr["pnl"] > 0
        d["pnl"] = round(d["pnl"] + tr["pnl"], 2)
    meta = dict(empty_meta, start_ts=int(timeline[0]), end_ts=int(timeline[-1]))
    return BacktestResult(
        metrics=metrics,
        equity=_downsample(timeline, equity, equity_points),
        benchmark=_downsample(timeline, bench, equity_points),
        trades=trades,
        per_symbol=per_symbol,
        meta=meta,
    )


def run_backtest(
    spec: StrategySpec,
    data: dict[str, pd.DataFrame],
    rules: MarketRules,
    params: dict | None = None,
    capital: float = 10_000_000,
    start_ts: int | None = None,
    end_ts: int | None = None,
) -> BacktestResult:
    return simulate(prepare(spec, data, rules, params), capital, start_ts, end_ts)


def load_data(feed, symbols: list[str], tf: str, end_ts: int, bars: int) -> dict[str, pd.DataFrame]:
    return {symbol: feed.candles(symbol, tf, end_ts, bars) for symbol in symbols}
