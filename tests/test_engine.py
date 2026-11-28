"""가상 브로커와 자동매매 엔진."""

import pytest

from javis.brokers import create_brokers
from javis.engine.clock import ManualClock
from javis.engine.trader import EngineError, TradingEngine
from javis.storage.db import Database
from javis.strategy.schema import parse_strategy
from javis.timeutil import STOCK_CAL


def always(entry_op=">", risk=None, timeframe="1m", exit_=None):
    data = {"id": "always", "name": "항상 진입", "timeframe": timeframe, "indicators": [],
            "entry": {"all": [{"left": "close", "op": entry_op, "right": 0}]},
            "risk": {"position_size_pct": 50, "max_positions": 2, **(risk or {"max_holding_bars": 3})}}
    if exit_:
        data["exit"] = exit_
    return parse_strategy(data)


@pytest.fixture
def env(feed, now):
    db = Database(":memory:")
    clock = ManualClock(now + 3600)  # 월요일 10:00
    brokers = create_brokers(db, feed, clock, 10_000_000, 5_000_000)
    engine = TradingEngine(db, feed, brokers, clock)
    engine.STEP_BUDGET = 60
    return db, clock, brokers, engine


def run(engine, clock, minutes):
    for _ in range(minutes):
        clock.advance(60)
        engine.step()


# --- 브로커 ---------------------------------------------------------------
def test_market_order_fees_and_tax(env, feed):
    _db, clock, brokers, _engine = env
    kis = brokers["kis"]
    px = feed.price("005930", clock.now())
    o = kis.place_order("005930", "buy", 10)
    assert o.filled and o.filled_qty == 10
    assert o.avg_fill_price >= px and o.avg_fill_price <= px * 1.002  # 슬리피지 + 호가단위 올림
    assert o.fee == pytest.approx(o.amount * 0.00015) and o.tax == 0
    assert kis.cash == pytest.approx(10_000_000 - o.amount - o.fee)
    s = kis.place_order("005930", "sell", 10)
    assert s.filled and s.tax == pytest.approx(s.amount * 0.002) and s.avg_fill_price <= px
    assert "005930" not in kis.positions
    assert kis.cash == pytest.approx(10_000_000 - o.amount - o.fee + s.amount - s.fee - s.tax)


def test_order_rejections(env, now):
    _db, clock, brokers, _engine = env
    kis, upbit = brokers["kis"], brokers["upbit"]
    assert "부족" in kis.place_order("005930", "buy", 10_000_000).message
    assert "부족" in kis.place_order("005930", "sell", 1).message
    assert "거래할 수 없는" in kis.place_order("KRW-BTC", "buy", 1).message
    assert "최소 주문" in upbit.place_order("KRW-XRP", "buy", 0.5).message
    assert "수량이 0" in kis.place_order("005930", "buy", 0.4).message  # 주식은 1주 단위
    clock.set(now - 3600)  # 장 시작 전
    assert "운영 시간" in kis.place_order("005930", "buy", 1).message
    assert upbit.place_order("KRW-BTC", "buy", 0.001).filled  # 가상자산은 24시간


def test_limit_order_fill_cancel_and_day_expiry(env, feed):
    db, clock, brokers, _engine = env
    kis = brokers["kis"]
    px = feed.price("005930", clock.now())
    far = kis.place_order("005930", "buy", 1, type="limit", price=px * 0.5)
    assert far.status == "open" and kis.available_cash() < kis.cash
    near = kis.place_order("005930", "buy", 1, type="limit", price=px * 0.999)
    hit = False
    for _ in range(120):
        clock.advance(60)
        if any(o.id == near.id for o in kis.sync(clock.now())):
            hit = True
            break
    assert hit and near.avg_fill_price <= near.price
    marketable = kis.place_order("005930", "sell", 1, type="limit", price=px * 0.5)
    assert marketable.filled  # 즉시 체결 가능한 지정가는 현재가로 체결
    clock.set(clock.now() + 86400)
    kis.sync(clock.now())
    assert db.one("SELECT status, message FROM orders WHERE id = ?", (far.id,))["status"] == "cancelled"
    assert kis.open_orders() == [] and kis.available_cash() == pytest.approx(kis.cash)


def test_broker_state_persists(env, feed):
    db, clock, brokers, _engine = env
    brokers["upbit"].place_order("KRW-ETH", "buy", 0.1)
    again = create_brokers(db, feed, clock, 1, 1)["upbit"]
    assert again.cash == pytest.approx(brokers["upbit"].cash) and again.positions["KRW-ETH"]["qty"] == pytest.approx(0.1)


# --- 엔진 -----------------------------------------------------------------
def test_bot_trades_and_ledger_matches_account(env):
    db, clock, brokers, engine = env
    bot = engine.create_bot("테스트", always(), ["KRW-BTC", "KRW-ETH", "KRW-XRP"], 1_000_000, start=True)
    engine.step()
    run(engine, clock, 12)
    sides = [r["side"] for r in db.query("SELECT side FROM trades ORDER BY id")]
    reasons = {r["reason"] for r in db.query("SELECT reason FROM trades")}
    assert sides.count("buy") >= 4 and sides.count("sell") >= 2
    assert reasons == {"entry_signal", "time_exit"}
    assert len(bot.positions) <= 2  # max_positions
    upbit = brokers["upbit"]
    assert upbit.cash == pytest.approx(upbit.initial_cash - bot.capital + bot.cash, abs=0.01)
    for symbol, p in bot.positions.items():
        assert upbit.positions[symbol]["qty"] == pytest.approx(p.qty)
    view = engine.bot_view(bot)
    assert view["n_trades"] == sides.count("sell") and view["equity"] == pytest.approx(bot.capital + view["pnl"])
    assert engine.unallocated_cash("upbit") == pytest.approx(upbit.initial_cash - bot.capital, abs=0.01)


def test_stop_loss_guard_fires(env):
    db, clock, _brokers, engine = env
    engine.create_bot("손절", always(risk={"stop_loss_pct": 0.05}), ["KRW-DOGE", "KRW-XRP"], 1_000_000, start=True)
    engine.step()
    run(engine, clock, 40)
    rows = db.query("SELECT price, reason, pnl_pct FROM trades WHERE side = 'sell'")
    assert rows and all(r["reason"] == "stop_loss" for r in rows)
    assert all(r["pnl_pct"] < 0 for r in rows)


def test_stopped_bot_keeps_guards_but_no_new_entries(env):
    db, clock, _brokers, engine = env
    bot = engine.create_bot("정지", always(risk={"stop_loss_pct": 0.05}), ["KRW-DOGE"], 500_000, start=True)
    engine.step()
    run(engine, clock, 1)
    assert bot.positions
    engine.stop_bot(bot.id)
    run(engine, clock, 60)
    assert not bot.positions  # 손절 보호는 계속 동작
    assert db.one("SELECT COUNT(*) AS n FROM trades WHERE side = 'buy'")["n"] == 1  # 재진입 없음


def test_daily_signal_deferred_to_next_open(env, feed, now):
    db, clock, _brokers, engine = env
    clock.set(now + 6 * 3600 + 28 * 60)  # 월요일 15:28
    bot = engine.create_bot("일봉", always(timeframe="1d", risk={"stop_loss_pct": 50}), ["005930"], 2_000_000, start=True)
    engine.step()
    run(engine, clock, 5)  # 15:33 — 일봉 마감 후 장이 닫혀 주문 보류
    assert not bot.positions and bot.deferred["005930"]["side"] == "buy"
    assert db.one("SELECT COUNT(*) AS n FROM trades")["n"] == 0
    clock.set(now + 86400 + 120)  # 화요일 09:02
    engine.step()
    assert "005930" in bot.positions and not bot.deferred
    trade = db.one("SELECT ts, price FROM trades")
    idx = STOCK_CAL.closed_count(now + 86400)
    open_px = float(feed.minute_bars("005930", idx, idx + 1)["open"][0])
    assert trade["ts"] == now + 86400  # 화요일 09:00 시가에 체결
    assert open_px <= trade["price"] <= open_px * 1.002


def test_kill_switch_and_resume(env):
    db, clock, brokers, engine = env
    bot = engine.create_bot("킬", always(risk={"stop_loss_pct": 50}), ["KRW-BTC", "KRW-ETH"], 1_000_000, start=True)
    engine.step()
    run(engine, clock, 2)
    assert bot.positions
    engine.kill_switch(liquidate=True)
    assert not bot.positions and bot.status == "stopped" and engine.risk.halted
    assert brokers["upbit"].positions == {}
    engine.start_bot(bot.id)
    run(engine, clock, 3)
    assert not bot.positions  # 정지 해제 전에는 진입 차단
    engine.resume()
    run(engine, clock, 2)
    assert bot.positions


def test_daily_loss_limit_halts_entries(env):
    _db, clock, _brokers, engine = env
    engine.risk.update_settings({"daily_loss_limit_pct": 1.0})
    engine.step()
    start = engine.db.kv_get("engine.day_start")
    start["equity"]["total"] *= 1.05  # 시작 평가금액을 올려 손실 5% 상황을 만든다
    engine.db.kv_set("engine.day_start", start)
    engine._last_snapshot_real = 0.0
    run(engine, clock, 11)
    assert engine.risk.halted and engine.risk.halt_kind == "daily_loss"
    clock.advance(86400)
    engine.step()
    assert not engine.risk.halted  # 날짜가 바뀌면 자동 해제


def test_bot_validation_and_manual_orders(env):
    _db, _clock, brokers, engine = env
    with pytest.raises(EngineError, match="함께"):
        engine.create_bot("x", always(), ["KRW-BTC", "005930"], 1000)
    with pytest.raises(EngineError, match="부족"):
        engine.create_bot("x", always(), ["KRW-BTC"], 6_000_000)
    with pytest.raises(EngineError, match="종목"):
        engine.create_bot("x", always(), [], 1000)
    bot = engine.create_bot("x", always(risk={"stop_loss_pct": 50}), ["KRW-BTC"], 4_000_000, start=True)
    with pytest.raises(EngineError, match="배분되지 않은"):
        engine.manual_order("upbit", "KRW-ETH", "buy", amount=2_000_000)
    o = engine.manual_order("upbit", "KRW-ETH", "buy", amount=500_000)
    assert o.filled and brokers["upbit"].positions["KRW-ETH"]["qty"] == pytest.approx(o.filled_qty)
    with pytest.raises(EngineError, match="수동 매도 가능"):
        engine.manual_order("upbit", "KRW-ETH", "sell", qty=o.filled_qty * 2)
    engine.step()
    run(engine, engine.clock, 2)
    assert bot.positions
    with pytest.raises(EngineError, match="먼저 청산"):
        engine.delete_bot(bot.id)
    engine.liquidate_bot(bot.id)
    engine.delete_bot(bot.id)
    assert engine.bots() == []


def test_engine_restores_bots_from_db(env, feed):
    db, clock, brokers, engine = env
    bot = engine.create_bot("복원", always(risk={"stop_loss_pct": 50}), ["KRW-SOL"], 800_000, start=True)
    engine.step()
    run(engine, clock, 2)
    again = TradingEngine(db, feed, create_brokers(db, feed, clock, 1, 1), clock)
    restored = again.get_bot(bot.id)
    assert restored.status == "running" and restored.cash == pytest.approx(bot.cash)
    assert restored.positions["KRW-SOL"].qty == pytest.approx(bot.positions["KRW-SOL"].qty)


def test_reset_virtual(env):
    db, clock, brokers, engine = env
    engine.create_bot("r", always(), ["KRW-BTC"], 1_000_000, start=True)
    engine.step()
    run(engine, clock, 3)
    engine.reset_virtual()
    assert engine.bots() == [] and brokers["upbit"].cash == 5_000_000 and brokers["upbit"].positions == {}
    assert db.one("SELECT COUNT(*) AS n FROM trades")["n"] == 0
