"""보조지표: 알려진 값·불변식·미래 참조 없음."""

import numpy as np
import pandas as pd
import pytest

from javis.indicators import REGISTRY, Frame, IndicatorError, resolve_params


def make_df(close, high=None, low=None, volume=None):
    close = np.asarray(close, dtype=float)
    n = len(close)
    return pd.DataFrame({
        "ts": np.arange(n) * 60, "open": np.concatenate([[close[0]], close[:-1]]),
        "high": close + 1 if high is None else high, "low": close - 1 if low is None else low,
        "close": close, "volume": np.full(n, 100.0) if volume is None else volume,
        "day": np.arange(n) // 10, "bar_in_day": np.arange(n) % 10,
    })


def run(key, df, **params):
    ind = REGISTRY[key]
    return {k: np.asarray(v, dtype=float) for k, v in ind.fn(Frame(df), **resolve_params(ind, params)).items()}


def test_sma_ema_known_values():
    df = make_df([1, 2, 3, 4, 5, 6])
    sma = run("sma", df, period=3)["value"]
    assert np.isnan(sma[:2]).all() and sma[2:].tolist() == [2, 3, 4, 5]
    ema = run("ema", df, period=3)["value"]
    # y0=1, alpha=0.5 → 1.5, 2.25, 3.125, ...
    assert ema[2] == pytest.approx(2.25) and ema[3] == pytest.approx(3.125)


def test_rsi_bounds_and_extremes():
    up = run("rsi", make_df(np.arange(1, 40, dtype=float)), period=14)["value"]
    assert up[-1] == pytest.approx(100.0)
    down = run("rsi", make_df(np.arange(40, 1, -1, dtype=float)), period=14)["value"]
    assert down[-1] == pytest.approx(0.0)
    rng = np.random.default_rng(1)
    mixed = run("rsi", make_df(100 + np.cumsum(rng.normal(0, 1, 300))), period=14)["value"]
    assert np.nanmin(mixed) >= 0 and np.nanmax(mixed) <= 100


def test_bollinger_and_donchian_relations():
    rng = np.random.default_rng(2)
    close = 100 + np.cumsum(rng.normal(0, 1, 200))
    df = make_df(close)
    bb = run("bbands", df, period=20, mult=2.0)
    ok = ~np.isnan(bb["upper"])
    assert (bb["upper"][ok] >= bb["middle"][ok]).all() and (bb["middle"][ok] >= bb["lower"][ok]).all()
    assert bb["middle"][ok] == pytest.approx(pd.Series(close).rolling(20).mean().to_numpy()[ok])
    dc = run("donchian", df, period=10)
    assert dc["upper"][-1] == df["high"].tail(10).max() and dc["lower"][-1] == df["low"].tail(10).min()


def test_macd_and_atr():
    rng = np.random.default_rng(3)
    df = make_df(100 + np.cumsum(rng.normal(0, 1, 200)))
    macd = run("macd", df)
    assert macd["hist"][-1] == pytest.approx(macd["macd"][-1] - macd["signal"][-1])
    flat = make_df(np.full(50, 100.0))
    assert run("atr", flat, period=14)["value"][-1] == pytest.approx(2.0)  # 고가-저가 = 2


def test_prevday_and_vbreak():
    close = np.arange(1, 31, dtype=float)
    df = make_df(close)
    pv = run("prevday", df)
    # 둘째 날(봉 10~19)의 전일 고가 = 첫날 고가 최댓값
    assert pv["high"][15] == df["high"].iloc[:10].max()
    assert pv["day_open"][15] == df["open"].iloc[10]
    vb = run("vbreak", df, k=0.5)["target"]
    assert vb[15] == pytest.approx(pv["day_open"][15] + 0.5 * pv["range"][15])
    assert np.isnan(vb[:10]).all()


@pytest.mark.parametrize("key", sorted(REGISTRY))
def test_no_lookahead(key):
    """앞부분만 잘라 계산한 값이 전체로 계산한 값과 같아야 한다(미래 데이터 미사용)."""
    rng = np.random.default_rng(7)
    n = 260
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    high = close * (1 + np.abs(rng.normal(0, 0.004, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.004, n)))
    df = make_df(close, high, low, rng.uniform(50, 500, n))
    full = run(key, df)
    part = run(key, df.iloc[:200].reset_index(drop=True))
    for name, values in part.items():
        np.testing.assert_allclose(values, full[name][:200], rtol=1e-9, atol=1e-9, equal_nan=True, err_msg=f"{key}.{name}")


def test_param_validation():
    ind = REGISTRY["rsi"]
    with pytest.raises(IndicatorError):
        resolve_params(ind, {"period": 0})
    with pytest.raises(IndicatorError):
        resolve_params(ind, {"length": 14})
    with pytest.raises(IndicatorError):
        resolve_params(ind, {"period": 14.5})
    assert resolve_params(ind, {"period": 14.0}) == {"period": 14, "source": "close"}
