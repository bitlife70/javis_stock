"""웹 API: 인증, 주요 흐름."""

import shutil
import time

import pytest
from fastapi.testclient import TestClient

from javis.api.app import create_app
from javis.config import Settings
from javis.engine.clock import ManualClock
from tests.conftest import MONDAY_OPEN, ROOT


def make_client(tmp_path, password=None):
    settings = Settings(data_dir=tmp_path, strategies_dir=tmp_path / "strategies", password=password, secret="s" * 32)
    (tmp_path / "strategies" / "user").mkdir(parents=True)
    shutil.copytree(ROOT / "strategies" / "builtin", tmp_path / "strategies" / "builtin")
    clock = ManualClock(MONDAY_OPEN + 3600)
    app = create_app(settings, clock=clock, start_engine=False)
    return TestClient(app), app.state.javis, clock


@pytest.fixture
def client(tmp_path):
    c, state, clock = make_client(tmp_path)
    with c:
        yield c, state, clock


def test_auth_required_when_password_set(tmp_path):
    c, _state, _clock = make_client(tmp_path, password="hunter2!")
    with c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/auth").json() == {"auth_required": True, "authenticated": False}
        assert c.get("/api/summary").status_code == 401
        assert c.post("/api/kill", json={"liquidate": True}).status_code == 401
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
        assert c.post("/api/login", json={"password": "hunter2!"}).status_code == 200
        assert c.get("/api/summary").status_code == 200
        c.post("/api/logout")
        assert c.get("/api/summary").status_code == 401
        for _ in range(5):
            c.post("/api/login", json={"password": "nope"})
        assert c.post("/api/login", json={"password": "hunter2!"}).status_code == 429  # 시도 횟수 제한


def test_forged_cookie_rejected(tmp_path):
    from javis.api.auth import COOKIE_NAME, make_token

    c, _state, _clock = make_client(tmp_path, password="pw")
    with c:
        c.cookies.set(COOKIE_NAME, make_token("other-secret"))
        assert c.get("/api/summary").status_code == 401
        c.cookies.set(COOKIE_NAME, f"{int(time.time()) - 10}.abcd.deadbeef")
        assert c.get("/api/summary").status_code == 401


def test_summary_markets_candles(client):
    c, _state, _clock = client
    s = c.get("/api/summary").json()
    assert s["total"]["equity"] == 15_000_000 and {a["broker"] for a in s["accounts"]} == {"kis", "upbit"}
    assert all(a["market_open"] for a in s["accounts"])
    m = c.get("/api/markets").json()["items"]
    assert len(m) == 20 and all(x["price"] > 0 for x in m)
    r = c.get("/api/candles", params={"symbol": "005930", "tf": "15m", "count": 100, "strategy_id": "bb_reversion"}).json()
    assert len(r["candles"]) == 100 and {i["id"] for i in r["indicators"]} == {"bb", "rsi"}
    assert all(len(v) == 100 for i in r["indicators"] for v in i["outputs"].values())
    assert c.get("/api/candles", params={"symbol": "NOPE"}).status_code == 404
    assert c.get("/api/candles", params={"symbol": "005930", "tf": "7m"}).status_code == 400


def test_strategy_crud_and_backtest(client):
    c, _state, _clock = client
    items = c.get("/api/strategies").json()["items"]
    assert len(items) >= 10 and all(i["source"] == "builtin" for i in items)
    spec = c.get("/api/strategies/golden_cross").json()["spec"]
    bad = c.post("/api/strategies/validate", json={**spec, "entry": {"all": [{"left": "nope", "op": ">", "right": 1}]}})
    assert bad.status_code == 422 and "알 수 없는 참조" in bad.json()["errors"][0]
    assert c.post("/api/strategies", json=spec).status_code == 422  # 기본 제공 id로는 저장 불가
    mine = {**spec, "id": "mine", "name": "내 전략", "author": "user"}
    assert c.post("/api/strategies", json=mine).json()["source"] == "user"
    assert c.post("/api/strategies", json=mine).status_code == 422  # 덮어쓰기 표시 없이 중복
    assert c.post("/api/strategies", json={**mine, "overwrite": True}).status_code == 200
    bt = c.post("/api/backtest", json={"strategy_id": "mine", "market": "crypto", "bars": 300, "params": {"fast": 5, "slow": 40}}).json()
    assert bt["meta"]["params"] == {"fast": 5, "slow": 40} and bt["meta"]["market"] == "crypto"
    assert bt["metrics"]["n_trades"] == len(bt["trades"]) and bt["equity"]
    inline = c.post("/api/backtest", json={"strategy": {**mine, "id": "draft"}, "symbols": ["005930"]}).json()
    assert inline["meta"]["symbols"] == ["005930"]
    assert c.post("/api/backtest", json={"strategy_id": "volatility_breakout", "market": "stock"}).status_code == 400
    assert c.delete("/api/strategies/mine").status_code == 200
    assert c.delete("/api/strategies/golden_cross").status_code == 422
    assert c.get("/api/strategies/mine").status_code == 404


def test_bot_lifecycle_and_trading(client):
    c, state, clock = client
    body = {"strategy_id": "stoch_mfi_swing", "symbols": ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-SOL"],
            "capital": 2_000_000, "timeframe": "5m", "start": True}
    bot = c.post("/api/bots", json=body).json()
    assert bot["status"] == "running" and bot["broker"] == "upbit"
    assert c.post("/api/bots", json={**body, "capital": 9e9}).status_code == 400
    state.engine.STEP_BUDGET = 60
    state.engine.step()
    for _ in range(72):
        clock.advance(600)
        state.engine.step()
    detail = c.get(f"/api/bots/{bot['id']}").json()
    trades = c.get("/api/trades", params={"bot_id": bot["id"]}).json()["items"]
    assert trades and detail["n_trades"] == sum(1 for t in trades if t["side"] == "sell")
    assert trades[0]["reason_label"] and trades[-1]["detail"]["values"]  # 진입 근거(지표 값) 기록
    chart = c.get("/api/candles", params={"symbol": trades[0]["symbol"], "tf": "5m", "bot_id": bot["id"]}).json()
    assert "trades" in chart and chart["indicators"]
    assert c.get("/api/equity", params={"scope": f"bot:{bot['id']}"}).json()["series"]
    assert c.post(f"/api/bots/{bot['id']}/stop").json()["status"] == "stopped"
    c.post(f"/api/bots/{bot['id']}/liquidate")
    assert c.delete(f"/api/bots/{bot['id']}").status_code == 200
    assert c.get(f"/api/bots/{bot['id']}").status_code == 404


def test_explore_job_and_controls(client):
    c, _state, _clock = client
    job = c.post("/api/explore", json={"market": "crypto", "trials": 3, "strategy_ids": ["golden_cross", "supertrend_follow"],
                                       "symbols": ["KRW-BTC", "KRW-ETH"], "bars": 300}).json()
    for _ in range(100):
        j = c.get(f"/api/jobs/{job['id']}").json()
        if j["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert j["status"] == "done", j
    rows = j["result"]["rows"]
    assert [r["rank"] for r in rows] == [1, 2] and c.get("/api/explore").json()["items"][0]["id"] == job["id"]
    assert c.post("/api/sim/speed", json={"speed": 60}).json() == {"speed": 60.0}
    assert c.post("/api/sim/speed", json={"speed": 61}).status_code == 400
    assert c.put("/api/settings/risk", json={"daily_loss_limit_pct": 2.5}).json()["daily_loss_limit_pct"] == 2.5
    assert c.post("/api/kill", json={"liquidate": False}).json()["halted"] is True
    assert c.post("/api/resume").json()["halted"] is False
    o = c.post("/api/orders", json={"broker": "kis", "symbol": "005930", "side": "buy", "qty": 3}).json()
    assert o["status"] == "filled"
    lim = c.post("/api/orders", json={"broker": "kis", "symbol": "005930", "side": "sell", "qty": 1, "type": "limit",
                                      "price": o["avg_fill_price"] * 1.2}).json()
    assert lim["status"] == "open" and len(c.get("/api/orders").json()["items"]) == 1
    assert c.delete(f"/api/orders/{lim['id']}").json()["status"] == "cancelled"
    assert c.post("/api/orders", json={"broker": "kis", "symbol": "005930", "side": "sell", "qty": 99}).status_code == 400
    assert c.post("/api/sim/reset").json() == {"ok": True}
    assert c.get("/api/summary").json()["total"]["equity"] == 15_000_000


def test_static_app_and_headers(client):
    c, _state, _clock = client
    r = c.get("/")
    assert r.status_code == 200 and "Javis Stock" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert c.get("/js/app.js").status_code == 200 and c.get("/vendor/lightweight-charts.mjs").status_code == 200
    assert c.get("/api/summary").headers["x-content-type-options"] == "nosniff"
