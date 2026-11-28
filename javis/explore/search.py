"""전략 탐색: 여러 전략 × 파라미터 조합을 백테스트해 순위를 매긴다.

과최적화를 줄이기 위해 기간을 학습(in-sample)과 검증(out-of-sample)으로 나눈다.
파라미터는 학습 구간 성과로 고르고, 고른 조합을 검증 구간에서 다시 평가해
두 구간 점수를 함께 반영한 순위를 만든다.
"""

from __future__ import annotations

import itertools
import math
import random
import threading
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from javis.backtest.engine import prepare, simulate
from javis.brokers.rules import MarketRules
from javis.strategy.schema import StrategyError, StrategySpec

OBJECTIVES = {
    "sharpe": "샤프 지수",
    "calmar": "수익률 / 최대낙폭",
    "return": "총 수익률",
}

_SUMMARY_KEYS = (
    "total_return_pct", "mdd_pct", "sharpe", "n_trades", "win_rate_pct", "profit_factor",
    "benchmark_return_pct", "exposure_pct", "cagr_pct",
)


@dataclass
class ExploreConfig:
    trials: int = 30  # 전략당 시도할 파라미터 조합 수
    oos_ratio: float = 0.3  # 검증 구간 비율
    objective: str = "sharpe"
    min_trades: int = 5  # 이보다 거래가 적으면 점수를 깎는다
    top_k: int = 3  # 학습 구간 상위 몇 개를 검증할지
    capital: float = 10_000_000
    seed: int = 7


def param_values(p) -> list[float]:
    count = int(math.floor((p.max - p.min) / p.step + 1e-9)) + 1
    values = [p.min + i * p.step for i in range(max(count, 1))]
    if p.type == "int":
        return sorted({int(round(v)) for v in values})
    return [round(v, 6) for v in values]


def candidates(spec: StrategySpec, trials: int, seed: int) -> list[dict]:
    """기본값 + 격자에서 뽑은 파라미터 조합들."""
    default = spec.default_params()
    if not spec.params:
        return [default]
    names = list(spec.params)
    axes = [param_values(spec.params[n]) for n in names]
    total = math.prod(len(a) for a in axes)
    out = [default]
    seen = {tuple(default[n] for n in names)}
    if total <= trials:
        combos = itertools.product(*axes)
    else:
        rng = random.Random(seed)
        combos = (tuple(rng.choice(a) for a in axes) for _ in range(trials * 20))
    for combo in combos:
        if len(out) >= trials:
            break
        if combo in seen:
            continue
        seen.add(combo)
        out.append(dict(zip(names, combo)))
    return out


def score_of(metrics: dict, objective: str, min_trades: int) -> float:
    n = metrics.get("n_trades") or 0
    if n == 0:
        return -99.0
    if objective == "return":
        base = metrics.get("total_return_pct") or 0.0
    elif objective == "calmar":
        base = (metrics.get("total_return_pct") or 0.0) / max(metrics.get("mdd_pct") or 0.0, 1.0)
    else:
        sharpe = metrics.get("sharpe")
        base = -9.0 if sharpe is None else sharpe
    if n < min_trades and base > 0:
        base *= n / min_trades
    return float(base)


def _summary(metrics: dict) -> dict:
    return {k: metrics.get(k) for k in _SUMMARY_KEYS}


def explore(
    specs: list[StrategySpec],
    load: Callable[[str], dict[str, pd.DataFrame]],
    rules: MarketRules,
    config: ExploreConfig | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
) -> list[dict]:
    """전략들을 탐색해 점수 내림차순 결과를 돌려준다. `load(timeframe)`는 {종목: 캔들}을 준다."""
    cfg = config or ExploreConfig()
    plans = [(spec, candidates(spec, cfg.trials, cfg.seed)) for spec in specs]
    total = sum(len(c) + cfg.top_k for _, c in plans)
    done = 0
    rows: list[dict] = []

    def tick(message: str) -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, total, message)

    for spec, combos in plans:
        if cancel is not None and cancel.is_set():
            break
        data = load(spec.timeframe)
        stamps = [df["ts"] for df in data.values() if len(df)]
        if not stamps:
            done += len(combos) + cfg.top_k
            continue
        t0 = int(min(s.iloc[0] for s in stamps))
        t1 = int(max(s.iloc[-1] for s in stamps))
        split = int(t0 + (t1 - t0) * (1.0 - cfg.oos_ratio))

        scored: list[tuple[float, dict, dict]] = []
        failed: str | None = None
        for params in combos:
            if cancel is not None and cancel.is_set():
                break
            try:
                prep = prepare(spec, data, rules, params)
                res = simulate(prep, cfg.capital, end_ts=split - 1, equity_points=2)
                scored.append((score_of(res.metrics, cfg.objective, cfg.min_trades), params, res.metrics))
            except StrategyError as e:
                failed = str(e)
            tick(f"{spec.name} 학습 구간")
        if not scored:
            if failed:
                rows.append({"strategy_id": spec.id, "name": spec.name, "error": failed, "score": -999.0})
            done += cfg.top_k
            continue

        scored.sort(key=lambda x: x[0], reverse=True)
        best: dict | None = None
        for s_is, params, m_is in scored[: cfg.top_k]:
            prep = prepare(spec, data, rules, params)
            oos = simulate(prep, cfg.capital, start_ts=split, equity_points=2)
            s_oos = score_of(oos.metrics, cfg.objective, max(1, round(cfg.min_trades * cfg.oos_ratio)))
            combined = 0.5 * s_is + 0.5 * s_oos
            tick(f"{spec.name} 검증 구간")
            if best is None or combined > best["score"]:
                full = simulate(prep, cfg.capital, equity_points=120)
                best = {
                    "strategy_id": spec.id,
                    "name": spec.name,
                    "timeframe": spec.timeframe,
                    "tags": spec.tags,
                    "params": params,
                    "is_default": params == spec.default_params(),
                    "score": round(combined, 3),
                    "score_is": round(s_is, 3),
                    "score_oos": round(s_oos, 3),
                    "in_sample": _summary(m_is),
                    "out_of_sample": _summary(oos.metrics),
                    "full": full.metrics,
                    "equity": full.equity,
                    "benchmark": full.benchmark,
                    "split_ts": split,
                    "candidates": len(scored),
                    # 학습 구간에서만 좋고 검증 구간에서 무너지면 과최적화 의심
                    "overfit": bool(s_is > 0 and s_oos < 0.3 * s_is),
                }
        done += max(cfg.top_k - min(cfg.top_k, len(scored)), 0)
        if best is not None:
            rows.append(best)

    rows.sort(key=lambda r: r["score"], reverse=True)
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank
    if progress:
        progress(total, total, "완료")
    return rows
