"""웹 API 서버 (FastAPI). PC·모바일 브라우저에서 조회·제어한다."""

from __future__ import annotations

import asyncio
import json
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from javis import __version__
from javis.ai.claude_author import ClaudeAuthor, ClaudeError
from javis.api.auth import COOKIE_NAME, SESSION_TTL, LoginLimiter, check_password, make_token, verify_token
from javis.api.events import EventBus
from javis.api.jobs import Job, JobManager
from javis.backtest.engine import load_data, run_backtest
from javis.brokers import create_brokers
from javis.config import Settings
from javis.data.simfeed import SimFeed
from javis.engine.clock import SPEEDS, SimClock
from javis.engine.risk import DEFAULT_RISK
from javis.engine.trader import REASON_LABELS, EngineError, TradingEngine
from javis.explore.search import OBJECTIVES, ExploreConfig, explore
from javis.indicators import REGISTRY, catalog
from javis.storage.db import Database
from javis.strategy.compiler import compile_strategy, validate_strategy, warmup_bars
from javis.strategy.describe import describe_strategy, ref_label
from javis.strategy.schema import StrategyError, StrategySpec, parse_strategy
from javis.strategy.store import StrategyStore
from javis.timeutil import TIMEFRAMES

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
OPEN_PATHS = {"/api/login", "/api/auth", "/api/health"}


class AppState:
    def __init__(self, settings: Settings, clock=None):
        self.settings = settings
        self.db = Database(settings.db_path)
        self.feed = SimFeed()
        self.clock = clock or SimClock(self.db)
        self.events = EventBus()
        self.brokers = create_brokers(
            self.db, self.feed, self.clock, settings.kis_initial_cash, settings.upbit_initial_cash
        )
        self.engine = TradingEngine(self.db, self.feed, self.brokers, self.clock, self.events)
        self.store = StrategyStore(settings.strategies_dir)
        self.jobs = JobManager(self.db, self.events)
        self.author = ClaudeAuthor(
            settings.claude_bin, settings.claude_model, settings.claude_timeout,
            settings.data_dir / "claude_workdir", settings.claude_use_api_key,
        )
        self.limiter = LoginLimiter()

    def close(self) -> None:
        self.engine.stop()
        self.jobs.shutdown()
        self.db.close()


# ---------------------------------------------------------------------------
# 요청 모델
# ---------------------------------------------------------------------------
class LoginReq(BaseModel):
    password: str


class BacktestReq(BaseModel):
    strategy_id: str | None = None
    strategy: dict | None = None
    params: dict[str, float] | None = None
    market: Literal["stock", "crypto"] | None = None
    symbols: list[str] | None = None
    timeframe: str | None = None
    bars: int | None = Field(default=None, ge=100, le=6000)
    capital: float = Field(default=10_000_000, gt=0)


class ExploreReq(BaseModel):
    market: Literal["stock", "crypto"] = "stock"
    strategy_ids: list[str] | None = None
    symbols: list[str] | None = None
    trials: int = Field(default=20, ge=1, le=200)
    objective: Literal["sharpe", "calmar", "return"] = "sharpe"
    bars: int | None = Field(default=None, ge=200, le=6000)


class AiReq(BaseModel):
    request: str = Field(min_length=2, max_length=2000)
    market: Literal["stock", "crypto", "any"] = "any"
    timeframe: str | None = None
    count: int = Field(default=1, ge=1, le=5)
    base_strategy_id: str | None = None


class BotReq(BaseModel):
    name: str = ""
    strategy_id: str
    symbols: list[str]
    capital: float = Field(gt=0)
    params: dict[str, float] | None = None
    timeframe: str | None = None
    start: bool = False


class OrderReq(BaseModel):
    broker: str
    symbol: str
    side: Literal["buy", "sell"]
    qty: float | None = Field(default=None, gt=0)
    amount: float | None = Field(default=None, gt=0)
    type: Literal["market", "limit"] = "market"
    price: float | None = Field(default=None, gt=0)


class KillReq(BaseModel):
    liquidate: bool = False


class SpeedReq(BaseModel):
    speed: float


class RiskReq(BaseModel):
    daily_loss_limit_pct: float | None = Field(default=None, ge=0, le=100)
    max_order_krw: float | None = Field(default=None, ge=0)


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def _clean(values, digits: int = 6) -> list:
    arr = np.asarray(values, dtype=np.float64)
    return [None if not math.isfinite(v) else round(float(v), digits) for v in arr]


def _strategy_view(source: str, spec: StrategySpec, full: bool = False) -> dict:
    view = {
        "id": spec.id, "name": spec.name, "description": spec.description, "author": spec.author,
        "source": source, "market": spec.market, "timeframe": spec.timeframe, "tags": spec.tags,
        "params": {k: p.model_dump() for k, p in spec.params.items()},
        "indicator_types": sorted({i.type for i in spec.indicators}),
        **describe_strategy(spec),
    }
    if full:
        view["spec"] = spec.to_json_dict()
    return view


def create_app(settings: Settings | None = None, clock=None, start_engine: bool = True) -> FastAPI:
    settings = settings or Settings.load()
    state = AppState(settings, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_engine:
            state.engine.start()
        yield
        state.close()

    app = FastAPI(title="Javis Stock", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.javis = state
    engine, feed, store, db = state.engine, state.feed, state.store, state.db

    # --- 공통 처리 ---------------------------------------------------------
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in OPEN_PATHS and settings.auth_enabled:
            if not verify_token(settings.secret, request.cookies.get(COOKIE_NAME)):
                return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if not path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache")
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'",
            )
        return response

    @app.exception_handler(StrategyError)
    async def on_strategy_error(_request, exc: StrategyError):
        return JSONResponse({"detail": "전략 정의에 문제가 있습니다", "errors": exc.errors}, status_code=422)

    @app.exception_handler(EngineError)
    async def on_engine_error(_request, exc: EngineError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(KeyError)
    async def on_key_error(_request, exc: KeyError):
        return JSONResponse({"detail": str(exc.args[0]) if exc.args else "찾을 수 없습니다"}, status_code=404)

    def symbols_for(kind: str, requested: list[str] | None) -> list[str]:
        if requested:
            out = []
            for symbol in dict.fromkeys(requested):
                info = feed.info(symbol)
                if info.kind != kind:
                    raise EngineError(f"{info.name}은(는) {'주식' if kind == 'stock' else '가상자산'} 종목이 아닙니다")
                out.append(symbol)
            return out
        return [s.symbol for s in feed.symbols(kind)]

    def kind_of(spec: StrategySpec, market: str | None, symbols: list[str] | None) -> str:
        if symbols:
            return feed.info(symbols[0]).kind
        if market:
            return market
        return "crypto" if spec.market == "crypto" else "stock"

    def default_bars(tf: str) -> int:
        return 500 if tf == "1d" else 2000

    # --- 인증 --------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/auth")
    def auth_state(request: Request):
        ok = not settings.auth_enabled or verify_token(settings.secret, request.cookies.get(COOKIE_NAME))
        return {"auth_required": settings.auth_enabled, "authenticated": ok}

    @app.post("/api/login")
    def login(req: LoginReq, request: Request, response: Response):
        if not settings.auth_enabled:
            return {"ok": True}
        ip = request.client.host if request.client else "?"
        if state.limiter.blocked(ip):
            raise HTTPException(429, "로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요")
        if not check_password(settings.password or "", req.password):
            state.limiter.fail(ip)
            raise HTTPException(401, "비밀번호가 올바르지 않습니다")
        state.limiter.reset(ip)
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(
            COOKIE_NAME, make_token(settings.secret), max_age=SESSION_TTL, httponly=True, samesite="strict",
            secure=secure, path="/",
        )
        return {"ok": True}

    @app.post("/api/logout")
    def logout(response: Response):
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    # --- 대시보드 ----------------------------------------------------------
    @app.get("/api/summary")
    def summary():
        return engine.summary()

    @app.get("/api/equity")
    def equity(scope: str = "total", points: int = 300):
        return {"scope": scope, "series": engine.equity_history(scope, max(10, min(points, 1000)))}

    @app.get("/api/meta")
    def meta():
        return {
            "version": __version__,
            "timeframes": list(TIMEFRAMES),
            "speeds": list(SPEEDS),
            "objectives": OBJECTIVES,
            "reasons": REASON_LABELS,
            "symbols": [s.to_dict() for s in feed.symbols()],
            "brokers": [{"id": b.id, "name": b.name, "kind": b.kind, "mode": b.mode} for b in state.brokers.values()],
            "data_source": feed.source,
            "auth_enabled": settings.auth_enabled,
        }

    # --- 시세 --------------------------------------------------------------
    @app.get("/api/markets")
    def markets():
        now = state.clock.now()
        out = []
        for info in feed.symbols():
            q = feed.quote(info.symbol, now)
            out.append({**info.to_dict(), **q})
        return {"now": now, "items": out}

    @app.get("/api/candles")
    def candles(symbol: str, tf: str = "1d", count: int = 300, strategy_id: str | None = None,
                params: str | None = None, bot_id: str | None = None):
        if tf not in TIMEFRAMES:
            raise HTTPException(400, f"지원하지 않는 타임프레임: {tf}")
        count = max(20, min(count, 1500))
        info = feed.info(symbol)
        now = state.clock.now()
        spec = None
        overrides = None
        if bot_id:
            bot = engine.get_bot(bot_id)
            spec, overrides = bot.spec, bot.params
        elif strategy_id:
            _, spec = store.get(strategy_id)
            if params:
                try:
                    overrides = json.loads(params)
                except json.JSONDecodeError:
                    raise HTTPException(400, "params는 JSON이어야 합니다") from None
        extra = warmup_bars(spec, overrides) if spec else 0
        df = feed.candles(symbol, tf, now, count + extra, include_forming=True)
        cut = max(len(df) - count, 0)
        out: dict[str, Any] = {
            "symbol": symbol, "name": info.name, "kind": info.kind, "tf": tf,
            "candles": [
                [int(r.ts), r.open, r.high, r.low, r.close, r.volume]
                for r in df.iloc[cut:].itertuples(index=False)
            ],
        }
        if spec is not None:
            compiled = compile_strategy(spec, df, overrides)
            ts = df["ts"].to_numpy()[cut:]
            indicators = []
            for ind in spec.indicators:
                m = REGISTRY[ind.type]
                indicators.append({
                    "id": ind.id, "type": ind.type, "overlay": m.overlay,
                    "label": ref_label(spec, ind.id, compiled.params),
                    "outputs": {o: _clean(compiled.frame.series(f"{ind.id}.{o}").to_numpy()[cut:]) for o in m.outputs},
                })
            out["indicators"] = indicators
            # 신호는 봉 마감 시 확정되므로 진행 중인 마지막 봉은 제외
            entry, exit_ = compiled.entry[cut:], compiled.exit[cut:]
            out["signals"] = {
                "entry": [int(t) for t in ts[:-1][entry[:-1]]],
                "exit": [int(t) for t in ts[:-1][exit_[:-1]]],
            }
        if bot_id:
            rows = db.query(
                "SELECT ts, side, price, qty, reason, pnl_pct FROM trades WHERE bot_id = ? AND symbol = ? "
                "AND ts >= ? ORDER BY ts", (bot_id, symbol, int(df["ts"].iloc[cut]) if len(df) else 0),
            )
            out["trades"] = rows
        return out

    @app.get("/api/indicators")
    def indicators():
        return {"items": catalog()}

    # --- 전략 --------------------------------------------------------------
    @app.get("/api/strategies")
    def strategies():
        specs, invalid = store.load_all()
        return {"items": [_strategy_view(src, spec) for src, spec in specs.values()], "invalid": invalid}

    @app.get("/api/strategies/{strategy_id}")
    def strategy(strategy_id: str):
        source, spec = store.get(strategy_id)
        return _strategy_view(source, spec, full=True)

    @app.post("/api/strategies/validate")
    def strategy_validate(body: dict):
        spec = parse_strategy(body)
        validate_strategy(spec)
        return {"ok": True, **_strategy_view("draft", spec, full=True)}

    @app.post("/api/strategies")
    def strategy_save(body: dict):
        data = dict(body)
        overwrite = bool(data.pop("overwrite", False))
        spec = parse_strategy(data)
        store.save(spec, overwrite=overwrite)
        return _strategy_view("user", spec, full=True)

    @app.delete("/api/strategies/{strategy_id}")
    def strategy_delete(strategy_id: str):
        store.delete(strategy_id)
        return {"ok": True}

    # --- 백테스트 ----------------------------------------------------------
    def run_bt(req: BacktestReq) -> dict:
        if req.strategy is not None:
            spec = parse_strategy(req.strategy)
            validate_strategy(spec)
        elif req.strategy_id:
            _, spec = store.get(req.strategy_id)
        else:
            raise HTTPException(400, "strategy_id 또는 strategy가 필요합니다")
        kind = kind_of(spec, req.market, req.symbols)
        if spec.market not in ("any", kind):
            raise EngineError(f"이 전략은 {'가상자산' if spec.market == 'crypto' else '주식'} 전용입니다")
        symbols = symbols_for(kind, req.symbols)
        tf = req.timeframe or spec.timeframe
        if tf not in TIMEFRAMES:
            raise HTTPException(400, f"지원하지 않는 타임프레임: {tf}")
        bars = req.bars or default_bars(tf)
        params = spec.resolve_params(req.params)
        data = load_data(feed, symbols, tf, state.clock.now(), bars + warmup_bars(spec, params))
        start_ts = None
        longest = max(data.values(), key=len)
        if len(longest) > bars:
            start_ts = int(longest["ts"].iloc[-bars])
        broker = engine._broker_for_kind(kind)
        result = run_backtest(spec, data, broker.rules, params, req.capital, start_ts=start_ts)
        out = result.to_dict()
        for tr in out["trades"]:
            tr["name"] = feed.info(tr["symbol"]).name
        out["per_symbol"] = [
            {"symbol": s, "name": feed.info(s).name, **v} for s, v in sorted(out["per_symbol"].items())
        ]
        out["meta"].update({"timeframe": tf, "market": kind, "strategy_id": spec.id, "data_source": feed.source})
        return out

    @app.post("/api/backtest")
    def backtest(req: BacktestReq):
        return run_bt(req)

    # --- 전략 탐색 ---------------------------------------------------------
    @app.post("/api/explore")
    def explore_start(req: ExploreReq):
        specs_all, _ = store.load_all()
        if req.strategy_ids:
            specs = [specs_all[i][1] for i in req.strategy_ids if i in specs_all]
        else:
            specs = [spec for _, spec in specs_all.values()]
        specs = [s for s in specs if s.market in ("any", req.market)]
        if not specs:
            raise EngineError("탐색할 전략이 없습니다")
        symbols = symbols_for(req.market, req.symbols)
        rules = engine._broker_for_kind(req.market).rules
        now = state.clock.now()
        cache: dict[str, dict] = {}

        def load(tf: str) -> dict:
            if tf not in cache:
                cache[tf] = load_data(feed, symbols, tf, now, req.bars or (750 if tf == "1d" else 3000))
            return cache[tf]

        def work(job: Job):
            rows = explore(
                specs, load, rules, ExploreConfig(trials=req.trials, objective=req.objective),
                progress=lambda done, total, msg: job.set_progress(done / max(total, 1), msg),
                cancel=job.cancel,
            )
            return {"rows": rows, "market": req.market, "symbols": symbols, "objective": req.objective,
                    "trials": req.trials, "data_source": feed.source}

        job = state.jobs.submit("explore", req.model_dump(), work)
        return job.to_dict(with_result=False)

    @app.get("/api/explore")
    def explore_list():
        return {"items": state.jobs.list("explore")}

    # --- Claude 전략 제작 --------------------------------------------------
    @app.get("/api/ai/status")
    def ai_status():
        return state.author.status()

    @app.post("/api/ai/generate")
    def ai_generate(req: AiReq):
        if req.timeframe is not None and req.timeframe not in TIMEFRAMES:
            raise HTTPException(400, f"지원하지 않는 타임프레임: {req.timeframe}")
        base = feedback = None
        if req.base_strategy_id:
            _, base_spec = store.get(req.base_strategy_id)
            base = base_spec.to_json_dict()
            try:
                feedback = run_bt(BacktestReq(strategy_id=base_spec.id))["metrics"]
            except (StrategyError, EngineError):
                feedback = None

        def work(job: Job):
            job.set_progress(0.05, "Claude 호출 준비")
            existing = [spec.id for _, spec in store.list()]
            try:
                result = state.author.generate(
                    req.request, req.market, req.timeframe, req.count, existing, base, feedback,
                    progress=lambda msg: job.set_progress(min(job.progress + 0.3, 0.7), msg),
                )
            except ClaudeError as e:
                raise RuntimeError(str(e)) from None
            job.set_progress(0.85, "생성된 전략을 백테스트하는 중…")
            items = []
            for spec in result["strategies"]:
                item = {"strategy": spec.to_json_dict(), "view": _strategy_view("draft", spec)}
                try:
                    bt = run_bt(BacktestReq(strategy=spec.to_json_dict()))
                    item["backtest"] = {"metrics": bt["metrics"], "equity": bt["equity"],
                                        "benchmark": bt["benchmark"], "meta": bt["meta"]}
                except (StrategyError, EngineError, HTTPException) as e:
                    item["backtest_error"] = str(e)
                items.append(item)
            return {"strategies": items, "notes": result["notes"], "problems": result["problems"],
                    "usage": result["usage"]}

        job = state.jobs.submit("ai", req.model_dump(), work)
        return job.to_dict(with_result=False)

    @app.get("/api/ai/jobs")
    def ai_jobs():
        return {"items": state.jobs.list("ai")}

    @app.get("/api/jobs/{job_id}")
    def job_get(job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "작업을 찾을 수 없습니다")
        return job

    @app.post("/api/jobs/{job_id}/cancel")
    def job_cancel(job_id: str):
        return {"ok": state.jobs.cancel(job_id)}

    # --- 봇 ----------------------------------------------------------------
    @app.get("/api/bots")
    def bots():
        now = state.clock.now()
        return {"items": [engine.bot_view(b, now) for b in engine.bots()]}

    @app.post("/api/bots")
    def bot_create(req: BotReq):
        _, spec = store.get(req.strategy_id)
        bot = engine.create_bot(req.name, spec, req.symbols, req.capital, req.params, req.timeframe, req.start)
        return engine.bot_view(bot, detail=True)

    @app.get("/api/bots/{bot_id}")
    def bot_get(bot_id: str):
        bot = engine.get_bot(bot_id)
        view = engine.bot_view(bot, detail=True)
        view["describe"] = describe_strategy(bot.spec, bot.params)
        view["equity_series"] = engine.equity_history(f"bot:{bot_id}", 300)
        return view

    @app.post("/api/bots/{bot_id}/{action}")
    def bot_action(bot_id: str, action: str):
        if action == "start":
            bot = engine.start_bot(bot_id)
        elif action == "stop":
            bot = engine.stop_bot(bot_id)
        elif action == "liquidate":
            bot = engine.liquidate_bot(bot_id)
        else:
            raise HTTPException(404, "알 수 없는 동작")
        return engine.bot_view(bot)

    @app.delete("/api/bots/{bot_id}")
    def bot_delete(bot_id: str):
        engine.delete_bot(bot_id)
        return {"ok": True}

    # --- 주문·체결·로그 ----------------------------------------------------
    @app.get("/api/trades")
    def trades(bot_id: str | None = None, limit: int = 100, before_id: int | None = None):
        limit = max(1, min(limit, 500))
        where, args = ["1=1"], []
        if bot_id:
            where.append("bot_id = ?")
            args.append(bot_id)
        if before_id:
            where.append("id < ?")
            args.append(before_id)
        rows = db.query(f"SELECT * FROM trades WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", (*args, limit))
        names = {b.id: b.name for b in engine.bots()}
        for r in rows:
            r["name"] = engine._name(r["symbol"])
            r["bot_name"] = names.get(r["bot_id"]) if r["bot_id"] else None
            r["reason_label"] = REASON_LABELS.get(r["reason"], r["reason"])
            r["detail"] = json.loads(r.pop("detail_json")) if r.get("detail_json") else None
        return {"items": rows}

    @app.get("/api/orders")
    def orders(status: str = "open", limit: int = 100):
        limit = max(1, min(limit, 500))
        if status == "open":
            rows = db.query("SELECT * FROM orders WHERE status = 'open' ORDER BY created_ts DESC LIMIT ?", (limit,))
        else:
            rows = db.query("SELECT * FROM orders ORDER BY created_ts DESC, rowid DESC LIMIT ?", (limit,))
        for r in rows:
            r["name"] = engine._name(r["symbol"])
            r.pop("last_idx", None)
        return {"items": rows}

    @app.post("/api/orders")
    def order_create(req: OrderReq):
        if req.qty is None and req.amount is None:
            raise HTTPException(400, "수량 또는 금액을 입력하세요")
        order = engine.manual_order(req.broker, req.symbol, req.side, req.qty, req.amount, req.type, req.price)
        return order.to_dict()

    @app.delete("/api/orders/{order_id}")
    def order_cancel(order_id: str):
        return engine.cancel_order(order_id).to_dict()

    @app.get("/api/logs")
    def logs(limit: int = 100, level: str | None = None):
        limit = max(1, min(limit, 500))
        if level:
            rows = db.query("SELECT * FROM logs WHERE level = ? ORDER BY id DESC LIMIT ?", (level, limit))
        else:
            rows = db.query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r.pop("data_json", None)
        return {"items": rows}

    # --- 제어·설정 ---------------------------------------------------------
    @app.post("/api/kill")
    def kill(req: KillReq):
        engine.kill_switch(req.liquidate)
        return engine.summary()["engine"]

    @app.post("/api/resume")
    def resume():
        engine.resume()
        return engine.summary()["engine"]

    @app.get("/api/settings")
    def settings_get():
        return {
            "risk": engine.risk.settings, "risk_defaults": DEFAULT_RISK,
            "clock": {"speed": state.clock.speed, "speeds": list(SPEEDS), "now": state.clock.now(),
                      "offset": round(state.clock.offset())},
            "accounts": {"kis_initial_cash": settings.kis_initial_cash,
                         "upbit_initial_cash": settings.upbit_initial_cash},
            "fees": {b.id: {"fee_rate": b.rules.fee_rate, "sell_tax_rate": b.rules.sell_tax_rate,
                            "slippage_bps": b.rules.slippage_bps, "min_order_krw": b.rules.min_order_krw}
                     for b in state.brokers.values()},
            "auth_enabled": settings.auth_enabled,
            "mode": "virtual",
        }

    @app.put("/api/settings/risk")
    def settings_risk(req: RiskReq):
        return engine.risk.update_settings(req.model_dump(exclude_none=True))

    @app.post("/api/sim/speed")
    def sim_speed(req: SpeedReq):
        if req.speed not in SPEEDS:
            raise HTTPException(400, f"가능한 배속: {', '.join(str(s) for s in SPEEDS)}")
        engine.set_speed(req.speed)
        return {"speed": state.clock.speed}

    @app.post("/api/sim/reset")
    def sim_reset():
        engine.reset_virtual()
        return {"ok": True}

    # --- 실시간 이벤트 (SSE) -----------------------------------------------
    @app.get("/api/events")
    async def events(request: Request):
        queue = state.events.subscribe()

        async def stream():
            try:
                yield "retry: 3000\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        message = await asyncio.wait_for(queue.get(), timeout=15)
                        yield f"data: {json.dumps(message, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                state.events.unsubscribe(queue)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app
