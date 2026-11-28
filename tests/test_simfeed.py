"""가상 시세: 결정론, 봉 정합성, 캘린더."""

import numpy as np

from javis.data.simfeed import SimFeed
from javis.timeutil import CRYPTO_CAL, STOCK_CAL, fmt_kst


def test_calendar_roundtrip(now):
    assert fmt_kst(now) == "2026-11-30 09:00"
    assert STOCK_CAL.is_open(now) and STOCK_CAL.is_open(now + 6 * 3600 + 29 * 60)
    assert not STOCK_CAL.is_open(now - 1) and not STOCK_CAL.is_open(now + 6 * 3600 + 30 * 60)
    assert not STOCK_CAL.is_open(now - 86400)  # 일요일
    idx = STOCK_CAL.closed_count(now)
    assert STOCK_CAL.idx_to_ts(idx) == now
    assert STOCK_CAL.idx_to_ts(idx - 1) == now - 3 * 86400 + 6 * 3600 + 29 * 60  # 금요일 15:29
    assert STOCK_CAL.next_open_ts(now - 3600) == now
    assert CRYPTO_CAL.idx_to_ts(CRYPTO_CAL.closed_count(now)) == now
    arr = np.arange(idx - 800, idx + 800)
    back = np.array([STOCK_CAL.closed_count(int(t)) for t in STOCK_CAL.idx_to_ts(arr)])
    assert (back == arr).all()


def test_deterministic_and_random_access(now):
    a = SimFeed().candles("KRW-BTC", "5m", now, 200)
    b = SimFeed().candles("KRW-BTC", "5m", now, 200)
    assert a.equals(b)
    tail = SimFeed().candles("KRW-BTC", "5m", now, 50)
    assert tail.reset_index(drop=True).equals(a.tail(50).reset_index(drop=True))


def test_ohlc_consistency(feed, now):
    for symbol, tf in (("KRW-ETH", "1m"), ("005930", "15m"), ("086520", "1d")):
        df = feed.candles(symbol, tf, now, 300)
        assert len(df) == 300
        assert (df["high"] >= df[["open", "close"]].max(axis=1)).all()
        assert (df["low"] <= df[["open", "close"]].min(axis=1)).all()
        assert (df["volume"] >= 0).all() and (df["close"] > 0).all()
        assert df["ts"].is_monotonic_increasing


def test_timeframes_aggregate_consistently(feed, now):
    for symbol, small in (("005930", "30m"), ("KRW-XRP", "1h")):
        daily = feed.candles(symbol, "1d", now, 5)
        intraday = feed.candles(symbol, small, now, 5 * 30)
        agg = intraday.groupby("day").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                          close=("close", "last"), volume=("volume", "sum"))
        for _, row in daily.tail(3).iterrows():
            g = agg.loc[row["day"]]
            assert (g["open"], g["high"], g["low"], g["close"]) == (row["open"], row["high"], row["low"], row["close"])
            assert abs(g["volume"] - row["volume"]) < 1e-6 * max(row["volume"], 1)


def test_no_future_bars(feed, now):
    df = feed.candles("KRW-BTC", "1h", now + 1800, 10)
    assert df["ts"].iloc[-1] + 3600 <= now + 1800
    forming = feed.candles("KRW-BTC", "1h", now + 1800, 10, include_forming=True)
    assert len(forming) == 11 and forming["ts"].iloc[-1] == now


def test_tick_price_within_minute_bar(feed, now):
    t = now + 3600
    idx = STOCK_CAL.closed_count(t)
    bar = feed.minute_bars("005930", idx, idx + 1)
    for s in range(0, 60, 7):
        px = feed.price("005930", t + s)
        assert bar["low"][0] <= px <= bar["high"][0]
    assert feed.price("005930", t) == bar["open"][0]
    # 장 마감 후에는 마지막 종가
    assert feed.price("005930", now - 3600) == feed.candles("005930", "1d", now, 1)["close"].iloc[-1]


def test_daily_volatility_calibrated(feed, now):
    for kind in ("stock", "crypto"):
        ratios = []
        for info in feed.symbols(kind):
            closes = feed.candles(info.symbol, "1d", now, 600)["close"].to_numpy()
            ratios.append(np.diff(np.log(closes)).std() / info.daily_vol)
        assert 0.85 < float(np.mean(ratios)) < 1.15
