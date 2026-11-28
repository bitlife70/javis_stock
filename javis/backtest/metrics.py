"""백테스트 성과 지표."""

from __future__ import annotations

import math

import numpy as np

from javis.timeutil import DAY, KST_OFFSET


def _round(v, nd=2):
    if v is None:
        return None
    v = float(v)
    return None if not math.isfinite(v) else round(v, nd)


def max_drawdown_pct(equity: np.ndarray) -> float:
    if len(equity) == 0:
        return 0.0
    peak = np.maximum.accumulate(equity)
    dd = (peak - equity) / peak
    return float(dd.max() * 100.0)


def daily_returns(ts: np.ndarray, equity: np.ndarray, capital: float) -> np.ndarray:
    """KST 날짜별 마지막 평가금액으로 일간 수익률을 만든다."""
    if len(ts) == 0:
        return np.empty(0)
    day = (ts + KST_OFFSET) // DAY
    last = np.flatnonzero(np.diff(day, append=day[-1] + 1))
    values = np.concatenate([[capital], equity[last]])
    return values[1:] / values[:-1] - 1.0


def compute_metrics(
    ts: np.ndarray,
    equity: np.ndarray,
    trades: list[dict],
    capital: float,
    days_per_year: int,
    exposure_pct: float,
    fees: float,
    benchmark_return_pct: float | None,
) -> dict:
    final = float(equity[-1]) if len(equity) else capital
    total_return = (final / capital - 1.0) * 100.0
    period_days = float(ts[-1] - ts[0]) / DAY if len(ts) > 1 else 0.0
    cagr = None
    if period_days >= 60 and final > 0:
        cagr = ((final / capital) ** (365.25 / period_days) - 1.0) * 100.0
    mdd = max_drawdown_pct(equity)

    rets = daily_returns(ts, equity, capital)
    sharpe = sortino = None
    if len(rets) >= 10:
        std = rets.std(ddof=1)
        if std > 1e-12:
            sharpe = rets.mean() / std * math.sqrt(days_per_year)
        downside = rets[rets < 0]
        if len(downside) >= 2:
            dstd = math.sqrt(float((downside**2).mean()))
            if dstd > 1e-12:
                sortino = rets.mean() / dstd * math.sqrt(days_per_year)
        if sharpe is None and abs(rets).max() < 1e-12:
            sharpe = 0.0

    pnls = np.array([t["pnl"] for t in trades], dtype=np.float64)
    pcts = np.array([t["pnl_pct"] for t in trades], dtype=np.float64)
    wins = pnls > 0
    n = len(trades)
    gross_win = float(pnls[wins].sum()) if n else 0.0
    gross_loss = float(-pnls[~wins].sum()) if n else 0.0
    if gross_loss > 0:
        profit_factor = min(gross_win / gross_loss, 99.0)
    else:
        profit_factor = 99.0 if gross_win > 0 else None

    return {
        "final_equity": _round(final, 0),
        "total_return_pct": _round(total_return),
        "cagr_pct": _round(cagr),
        "mdd_pct": _round(mdd),
        "sharpe": _round(sharpe),
        "sortino": _round(sortino),
        "calmar": _round(cagr / mdd) if cagr is not None and mdd > 0.01 else None,
        "n_trades": n,
        "win_rate_pct": _round(wins.mean() * 100.0) if n else None,
        "profit_factor": _round(profit_factor),
        "avg_trade_pct": _round(pcts.mean()) if n else None,
        "avg_win_pct": _round(pcts[wins].mean()) if wins.any() else None,
        "avg_loss_pct": _round(pcts[~wins].mean()) if n and (~wins).any() else None,
        "best_trade_pct": _round(pcts.max()) if n else None,
        "worst_trade_pct": _round(pcts.min()) if n else None,
        "avg_holding_bars": _round(np.mean([t["bars"] for t in trades]), 1) if n else None,
        "exposure_pct": _round(exposure_pct, 1),
        "fees_paid": _round(fees, 0),
        "period_days": _round(period_days, 1),
        "benchmark_return_pct": _round(benchmark_return_pct),
    }
