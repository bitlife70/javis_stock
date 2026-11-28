"""백테스터: 손으로 계산한 시나리오와 대조."""

import numpy as np
import pandas as pd
import pytest

from javis.backtest.engine import run_backtest
from javis.brokers.rules import MarketRules, rules_for
from javis.strategy.schema import parse_strategy

RULES = MarketRules(kind="crypto", fee_rate=0.001, sell_tax_rate=0.002, slippage_bps=0.0, min_order_krw=0.0,
                    qty_step=1.0, tick_table=((float("inf"), 0.01),))
CAPITAL = 1_000_000


def bars(rows):
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*rows))
    n = len(rows)
    return pd.DataFrame({"ts": np.arange(n) * 86400, "open": o, "high": h, "low": l, "close": c,
                         "volume": np.full(n, 1000.0), "day": np.arange(n), "bar_in_day": np.zeros(n, dtype=int)})


def spec(risk, exit_=True):
    data = {"id": "t", "name": "t", "indicators": [],
            "entry": {"all": [{"left": "close", "op": ">", "right": 101}]},
            "risk": {"position_size_pct": 50, "max_positions": 1, **risk}}
    if exit_:
        data["exit"] = {"all": [{"left": "close", "op": "<", "right": 100}]}
    return parse_strategy(data)


BASE = [(100, 101, 99, 100), (100, 103, 100, 102), (103, 106, 102, 105), (105, 107, 104, 106)]


def test_entry_next_open_and_exit_signal():
    df = bars(BASE + [(106, 106, 95, 96), (97, 98, 96, 97)])
    r = run_backtest(spec({}), {"X": df}, RULES, capital=CAPITAL)
    assert len(r.trades) == 1
    t = r.trades[0]
    # 2번 봉 시가 103에 매수: 예산 50만원 → floor(500000 / (103 × 1.001)) = 4849주
    assert (t["entry_price"], t["qty"], t["entry_ts"]) == (103.0, 4849.0, 2 * 86400)
    # 4번 봉 종가 96 < 100 → 5번 봉 시가 97에 매도
    assert (t["exit_price"], t["exit_ts"], t["reason"]) == (97.0, 5 * 86400, "exit_signal")
    cost = 4849 * 103 * 1.001
    proceeds = 4849 * 97 * (1 - 0.003)
    assert t["pnl"] == pytest.approx(proceeds - cost, abs=0.01)
    assert r.metrics["final_equity"] == pytest.approx(CAPITAL + proceeds - cost, abs=1)
    assert r.metrics["n_trades"] == 1 and r.metrics["win_rate_pct"] == 0


def test_stop_loss_intrabar_and_gap():
    # 손절가 = 103 × 0.95 = 97.85. 봉 중 저가가 닿으면 손절가에 체결
    r = run_backtest(spec({"stop_loss_pct": 5}), {"X": bars(BASE + [(106, 106, 95, 96), (97, 98, 96, 97)])}, RULES, capital=CAPITAL)
    assert (r.trades[0]["exit_price"], r.trades[0]["reason"], r.trades[0]["exit_ts"]) == (97.85, "stop_loss", 4 * 86400)
    # 갭 하락으로 시가가 손절가 아래면 시가에 체결
    r = run_backtest(spec({"stop_loss_pct": 5}), {"X": bars(BASE + [(96, 97, 94, 95), (95, 96, 94, 95)])}, RULES, capital=CAPITAL)
    assert (r.trades[0]["exit_price"], r.trades[0]["reason"]) == (96.0, "stop_loss")


def test_take_profit_and_same_bar_conflict():
    # 익절가 = 103 × 1.03 = 106.09 → 3번 봉 고가 107에서 익절
    r = run_backtest(spec({"take_profit_pct": 3}, exit_=False), {"X": bars(BASE + [(106, 106, 105, 106)])}, RULES, capital=CAPITAL)
    assert (r.trades[0]["exit_price"], r.trades[0]["reason"], r.trades[0]["exit_ts"]) == (106.09, "take_profit", 3 * 86400)
    # 한 봉에서 손절·익절이 모두 걸리면 손절로 본다
    rows = BASE[:2] + [(103, 108, 96, 100), (100, 101, 99, 100)]
    r = run_backtest(spec({"take_profit_pct": 3, "stop_loss_pct": 5}, exit_=False), {"X": bars(rows)}, RULES, capital=CAPITAL)
    assert r.trades[0]["reason"] == "stop_loss" and r.trades[0]["exit_ts"] == 2 * 86400


def test_trailing_stop_and_time_exit():
    rows = BASE[:2] + [(103, 110, 103, 109), (109, 120, 108, 119), (119, 119, 107, 108), (108, 109, 107, 108)]
    r = run_backtest(spec({"trailing_stop_pct": 10}, exit_=False), {"X": bars(rows)}, RULES, capital=CAPITAL)
    # 고점 120 → 추적 손절가 108, 4번 봉 저가 107에서 체결
    assert (r.trades[0]["exit_price"], r.trades[0]["reason"]) == (108.0, "trailing_stop")
    r = run_backtest(spec({"max_holding_bars": 2}, exit_=False), {"X": bars(rows)}, RULES, capital=CAPITAL)
    # 2·3번 봉 보유 후 4번 봉 시가에 청산 (이후 재진입 거래는 따로 기록됨)
    assert (r.trades[0]["exit_price"], r.trades[0]["reason"], r.trades[0]["bars"]) == (119.0, "time_exit", 2)


def test_window_and_max_positions():
    df = bars(BASE + [(106, 107, 105, 106)] * 6)
    two = {"A": df, "B": df.copy()}
    r = run_backtest(spec({"stop_loss_pct": 50}, exit_=False), two, RULES, capital=CAPITAL)
    assert len(r.trades) == 1  # max_positions=1 → 한 종목만 보유
    r = run_backtest(spec({"stop_loss_pct": 50}, exit_=False), {"A": df}, RULES, capital=CAPITAL, start_ts=5 * 86400)
    assert r.trades[0]["entry_ts"] == 6 * 86400  # 구간 첫 봉 마감 신호 → 다음 봉 진입
    assert r.meta["start_ts"] == 5 * 86400


def test_costs_reduce_returns(feed, store, now):
    from javis.backtest.engine import load_data

    spec_ = store.get("bb_reversion")[1]
    data = load_data(feed, ["KRW-BTC", "KRW-ETH", "KRW-XRP"], "1d", now, 500)
    with_costs = run_backtest(spec_, data, rules_for("crypto"))
    free = run_backtest(spec_, data, rules_for("crypto").with_overrides(fee_rate=0.0, slippage_bps=0.0))
    assert with_costs.metrics["n_trades"] > 0
    assert free.metrics["total_return_pct"] > with_costs.metrics["total_return_pct"]
    assert with_costs.metrics["fees_paid"] > 0 and free.metrics["fees_paid"] == 0
    assert 0 <= with_costs.metrics["mdd_pct"] <= 100
    assert len(with_costs.equity) > 10 and len(with_costs.equity) == len(with_costs.benchmark)


def test_explorer_ranks_and_splits(feed, store, now):
    from javis.backtest.engine import load_data
    from javis.explore.search import ExploreConfig, candidates, explore

    specs = [store.get(i)[1] for i in ("golden_cross", "bb_reversion")]
    combos = candidates(specs[0], 6, seed=1)
    assert combos[0] == specs[0].default_params() and len(combos) == 6
    assert len({tuple(sorted(c.items())) for c in combos}) == 6
    data = load_data(feed, ["KRW-BTC", "KRW-ETH"], "1d", now, 500)
    seen = []
    rows = explore(specs, lambda tf: data, rules_for("crypto"), ExploreConfig(trials=4),
                   progress=lambda done, total, msg: seen.append((done, total)))
    assert [r["rank"] for r in rows] == [1, 2] and rows[0]["score"] >= rows[1]["score"]
    assert seen[-1][0] == seen[-1][1]
    for r in rows:
        assert set(r["params"]) == set(store.get(r["strategy_id"])[1].params)
        assert r["split_ts"] > data["KRW-BTC"]["ts"].iloc[0]
