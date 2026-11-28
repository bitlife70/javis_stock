"""자동매매 엔진.

봇(전략 + 종목 + 배분 자본) 단위로 다음 역할을 수행한다.

  - 시세 감시   : 1분봉이 마감될 때마다 시각을 한 칸씩 전진시킨다.
  - 신호 판단   : 봇의 타임프레임 봉이 마감되면 전략을 평가해 진입/청산을 결정한다.
  - 리스크 관리 : 손절·익절·추적손절 감시, 일일 손실 한도, 비상 정지, 주문 금액 상한.
  - 주문 집행   : 브로커(한국투자증권/업비트)에 주문을 내고 봇별 장부에 체결을 반영한다.

체결 규칙은 백테스터와 같다: 봉 마감 시 판단 → 다음 봉 시가(= 마감 직후 현재가) 체결,
장이 닫혀 있으면 다음 장 시작 시가에 체결.
"""

from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from dataclasses import dataclass

from javis.brokers.base import Broker, Order
from javis.data.market import MarketData
from javis.engine.risk import RiskManager
from javis.storage.db import Database
from javis.strategy.compiler import compile_strategy, resolve_risk, snapshot, validate_strategy, warmup_bars
from javis.strategy.schema import StrategyError, StrategySpec, check_strategy, parse_strategy
from javis.timeutil import DAY, KST_OFFSET, calendar_for, fmt_kst, tf_minutes

REASON_LABELS = {
    "entry_signal": "진입 신호",
    "exit_signal": "청산 신호",
    "stop_loss": "손절",
    "trailing_stop": "추적 손절",
    "take_profit": "익절",
    "time_exit": "보유 기간 만료",
    "manual_exit": "수동 청산",
    "kill_switch": "비상 정지 청산",
    "manual": "수동 주문",
}


class EngineError(ValueError):
    pass


@dataclass
class BotPosition:
    symbol: str
    qty: float
    cost: float  # 매수 수수료 포함 총 매입 금액
    entry_price: float
    entry_ts: int
    highest: float
    stop_price: float = 0.0
    take_price: float = 0.0
    bars_held: int = 0


class Bot:
    def __init__(self, row: dict, positions: list[dict]):
        self.id: str = row["id"]
        self.name: str = row["name"]
        self.broker_id: str = row["broker"]
        self.strategy_id: str = row["strategy_id"]
        self.spec: StrategySpec = parse_strategy(json.loads(row["strategy_json"]))
        self.params: dict = json.loads(row["params_json"])
        self.symbols: list[str] = json.loads(row["symbols_json"])
        self.timeframe: str = row["timeframe"]
        self.capital: float = row["capital"]
        self.cash: float = row["cash"]
        self.realized_pnl: float = row["realized_pnl"]
        self.fees: float = row["fees"]
        self.n_trades: int = row["n_trades"]
        self.n_wins: int = row["n_wins"]
        self.status: str = row["status"]
        self.created_ts: int = row["created_ts"]
        self.started_ts: int | None = row["started_ts"]
        self.last_eval_ts: int | None = row["last_eval_ts"]
        state = json.loads(row.get("state_json") or "{}")
        self.deferred: dict[str, dict] = state.get("deferred", {})
        self.since_exit: dict[str, int] = state.get("since_exit", {})
        self.positions: dict[str, BotPosition] = {
            p["symbol"]: BotPosition(
                symbol=p["symbol"], qty=p["qty"], cost=p["cost"], entry_price=p["entry_price"],
                entry_ts=p["entry_ts"], highest=p["highest"], stop_price=p["stop_price"],
                take_price=p["take_price"], bars_held=p["bars_held"],
            )
            for p in positions
        }
        # 실행용 (저장하지 않음)
        self.trees = check_strategy(self.spec)
        self.risk = resolve_risk(self.spec, self.spec.resolve_params(self.params))
        self.lookback = max(warmup_bars(self.spec, self.params), 200)

    def state_json(self) -> str:
        return json.dumps({"deferred": self.deferred, "since_exit": self.since_exit}, ensure_ascii=False)


class TradingEngine:
    STEP_BUDGET = 0.7  # 한 번의 루프에서 밀린 봉을 처리하는 데 쓰는 최대 실제 시간(초)
    REALTIME_SKIP_MIN = 30  # 실시간(1배속)에서 이보다 긴 공백은 따라잡지 않고 건너뛴다
    SNAPSHOT_SIM_SEC = 600  # 평가금액 기록 간격(가상 시각 기준)
    LOOP_INTERVAL = 0.5

    def __init__(self, db: Database, feed: MarketData, brokers: dict[str, Broker], clock, events=None):
        self.db = db
        self.feed = feed
        self.brokers = brokers
        self.clock = clock
        self.events = events
        self.risk = RiskManager(db)
        self._lock = threading.RLock()
        self._bots: dict[str, Bot] = {}
        self._last_idx: dict[str, int] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_snapshot_sim = 0
        self._last_snapshot_real = 0.0
        self._last_clock_save = 0.0
        self._snapshots = 0
        self.lagging = False
        self.last_error: str | None = None
        self._load_bots()

    # ------------------------------------------------------------------
    # 수명 주기
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="javis-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.clock.save()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.step()
                self.last_error = None
            except Exception as e:  # noqa: BLE001 - 엔진 루프는 어떤 오류에도 죽지 않아야 한다
                self.last_error = f"{type(e).__name__}: {e}"
                try:
                    self._log("error", "engine", f"엔진 오류: {self.last_error}", {"trace": traceback.format_exc()[-2000:]})
                except Exception:  # noqa: BLE001
                    pass
            self._stop.wait(max(self.LOOP_INTERVAL - (time.monotonic() - started), 0.05))

    # ------------------------------------------------------------------
    # 저장·기록
    # ------------------------------------------------------------------
    def _load_bots(self) -> None:
        self._bots.clear()
        for row in self.db.query("SELECT * FROM bots ORDER BY created_ts"):
            positions = self.db.query("SELECT * FROM bot_positions WHERE bot_id = ?", (row["id"],))
            try:
                self._bots[row["id"]] = Bot(row, positions)
            except StrategyError as e:
                self.db.log(self.clock.now(), "error", "engine", f"봇 '{row['name']}'을 불러오지 못했습니다: {e}")

    def _save_bot(self, bot: Bot) -> None:
        self.db.execute(
            "UPDATE bots SET cash = ?, realized_pnl = ?, fees = ?, n_trades = ?, n_wins = ?, status = ?, "
            "started_ts = ?, last_eval_ts = ?, state_json = ? WHERE id = ?",
            (bot.cash, bot.realized_pnl, bot.fees, bot.n_trades, bot.n_wins, bot.status,
             bot.started_ts, bot.last_eval_ts, bot.state_json(), bot.id),
        )

    def _save_position(self, bot: Bot, p: BotPosition) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO bot_positions (bot_id, symbol, qty, cost, entry_price, entry_ts, highest, "
            "stop_price, take_price, bars_held) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bot.id, p.symbol, p.qty, p.cost, p.entry_price, p.entry_ts, p.highest, p.stop_price,
             p.take_price, p.bars_held),
        )

    def _log(self, level: str, source: str, message: str, data: dict | None = None, ts: int | None = None) -> None:
        row = self.db.log(ts if ts is not None else self.clock.now(), level, source, message, data)
        self._publish("log", row)

    def _publish(self, kind: str, data: dict | None = None) -> None:
        if self.events is not None:
            self.events.publish(kind, data)

    def _record_trade(
        self, ts: int, broker_id: str, bot: Bot | None, order: Order, reason: str,
        pnl: float | None = None, pnl_pct: float | None = None, detail: dict | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO trades (ts, broker, bot_id, symbol, side, qty, price, amount, fee, tax, pnl, pnl_pct, "
            "reason, order_id, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(ts), broker_id, bot.id if bot else None, order.symbol, order.side, order.filled_qty,
             order.avg_fill_price, order.amount, order.fee, order.tax, pnl, pnl_pct, reason, order.id,
             json.dumps(detail, ensure_ascii=False) if detail else None),
        )
        self._publish("trade", {"symbol": order.symbol, "side": order.side, "bot_id": bot.id if bot else None})

    def _name(self, symbol: str) -> str:
        try:
            return self.feed.info(symbol).name
        except KeyError:
            return symbol

    def _broker_for_kind(self, kind: str) -> Broker:
        for broker in self.brokers.values():
            if broker.kind == kind:
                return broker
        raise EngineError(f"{kind} 시장을 지원하는 브로커가 없습니다")

    # ------------------------------------------------------------------
    # 메인 스텝
    # ------------------------------------------------------------------
    def step(self, now: int | None = None) -> None:
        """현재 시각까지 마감된 1분봉을 순서대로 처리한다."""
        with self._lock:
            now = int(now if now is not None else self.clock.now())
            deadline = time.monotonic() + self.STEP_BUDGET
            before = dict(self._last_idx)
            slipped: int | None = None
            for kind in ("crypto", "stock"):
                reached = self._advance(kind, now, deadline)
                if reached is not None:
                    slipped = reached if slipped is None else min(slipped, reached)
            self.lagging = slipped is not None
            if slipped is not None:
                # 처리 속도가 배속을 못 따라가면 가상 시각을 처리된 지점으로 되돌린다
                self.clock.rebase(slipped)
                now = slipped
            self._housekeeping(now)
            advanced = self._last_idx != before
        if advanced:
            self._publish("tick", {"now": now})

    def _advance(self, kind: str, now: int, deadline: float) -> int | None:
        cal = calendar_for(kind)
        target = cal.closed_count(now) - 1
        last = self._last_idx.get(kind)
        if last is None:
            self._last_idx[kind] = target
            return None
        if target <= last:
            return None
        if self.clock.speed == 1 and target - last > self.REALTIME_SKIP_MIN:
            self._log("warn", "engine", f"{'주식' if kind == 'stock' else '가상자산'} 시세 {target - last}분 공백을 건너뜁니다")
            last = target - 1
        brokers = [b for b in self.brokers.values() if b.kind == kind]
        ids = {b.id for b in brokers}
        bots = [b for b in self._bots.values() if b.broker_id in ids]
        first = last + 1
        cache: dict[str, dict] = {}

        def bar(symbol: str, m: int) -> tuple[float, float, float]:
            arrays = cache.get(symbol)
            if arrays is None:
                arrays = cache[symbol] = self.feed.minute_bars(symbol, first, target + 1)
            k = m - first
            return float(arrays["open"][k]), float(arrays["high"][k]), float(arrays["low"][k])

        for m in range(first, target + 1):
            self._on_minute(cal, brokers, bots, m, bar)
            self._last_idx[kind] = m
            if m < target and time.monotonic() > deadline:
                return cal.bar_close_ts(m)
        return None

    def _on_minute(self, cal, brokers: list[Broker], bots: list[Bot], m: int, bar) -> None:
        t_open = int(cal.idx_to_ts(m))
        t_close = t_open + 60
        # 1) 미체결 지정가 주문 매칭
        for broker in brokers:
            for order in broker.sync(t_close):
                if order.bot_id is None:
                    self._record_trade(order.updated_ts, broker.id, None, order, "manual")
                    self._log("info", "order", f"지정가 체결: {self._name(order.symbol)} "
                              f"{'매수' if order.side == 'buy' else '매도'} {order.filled_qty:g} @ {order.avg_fill_price:,.0f}",
                              ts=order.updated_ts)
        # 2) 장 마감 중에 나온 주문을 이번 봉 시가에 체결
        for bot in bots:
            if not bot.deferred:
                continue
            for symbol, d in list(bot.deferred.items()):
                del bot.deferred[symbol]
                self._execute(bot, symbol, d["side"], d["reason"], t_open, ref_price=bar(symbol, m)[0],
                              detail=d.get("detail"), atr=d.get("atr"))
            self._save_bot(bot)
        # 3) 손절·익절·추적손절 감시 (정지된 봇의 보유분도 계속 보호)
        for bot in bots:
            for symbol in list(bot.positions):
                p = bot.positions[symbol]
                if p.entry_ts >= t_close:
                    continue
                self._check_guards(bot, p, *bar(symbol, m), t_close)
        # 4) 타임프레임 봉 마감 → 전략 평가
        for bot in bots:
            if bot.status == "running" and cal.bucket_closes_at(m, bot.timeframe):
                self._evaluate(bot, t_close)

    def _check_guards(self, bot: Bot, p: BotPosition, open_: float, high: float, low: float, t_close: int) -> None:
        stop, reason = p.stop_price, "stop_loss"
        trail = bot.risk.trailing_stop_pct
        if trail is not None:
            tstop = p.highest * (1.0 - trail / 100.0)
            if tstop > stop:
                stop, reason = tstop, "trailing_stop"
        if stop > 0 and low <= stop:
            self._execute(bot, p.symbol, "sell", reason, t_close - 1, ref_price=min(open_, stop))
        elif p.take_price > 0 and high >= p.take_price:
            self._execute(bot, p.symbol, "sell", "take_profit", t_close - 1, ref_price=max(open_, p.take_price))
        elif high > p.highest:
            p.highest = high
            self.db.execute(
                "UPDATE bot_positions SET highest = ? WHERE bot_id = ? AND symbol = ?", (high, bot.id, p.symbol)
            )

    def _evaluate(self, bot: Bot, t_close: int) -> None:
        broker = self.brokers[bot.broker_id]
        market_open = broker.is_market_open(t_close)
        risk = bot.risk
        entries: list[tuple[str, dict, float | None]] = []
        for symbol in bot.symbols:
            df = self.feed.candles(symbol, bot.timeframe, t_close, bot.lookback)
            if len(df) < 30:
                continue
            compiled = compile_strategy(bot.spec, df, bot.params, bot.trees)
            p = bot.positions.get(symbol)
            if p is not None:
                p.bars_held += 1
                self.db.execute(
                    "UPDATE bot_positions SET bars_held = ? WHERE bot_id = ? AND symbol = ?",
                    (p.bars_held, bot.id, symbol),
                )
                reason = None
                if compiled.exit[-1]:
                    reason = "exit_signal"
                elif risk.max_holding_bars is not None and p.bars_held >= risk.max_holding_bars:
                    reason = "time_exit"
                if reason and symbol not in bot.deferred:
                    detail = {"values": snapshot(bot.spec, compiled), "candle_ts": int(df["ts"].iloc[-1])}
                    self._submit(bot, symbol, "sell", reason, t_close, market_open, detail)
            else:
                since = bot.since_exit.get(symbol, 10**6) + 1
                bot.since_exit[symbol] = min(since, 10**6)
                if (compiled.entry[-1] and not compiled.exit[-1] and since > risk.cooldown_bars
                        and symbol not in bot.deferred):
                    detail = {"values": snapshot(bot.spec, compiled), "candle_ts": int(df["ts"].iloc[-1])}
                    atr = None
                    if compiled.atr is not None and compiled.atr[-1] == compiled.atr[-1]:
                        atr = float(compiled.atr[-1])
                    entries.append((symbol, detail, atr))
        for symbol, detail, atr in entries:
            pending_buys = sum(1 for d in bot.deferred.values() if d["side"] == "buy")
            if len(bot.positions) + pending_buys >= risk.max_positions:
                self._log("info", "signal", f"[{bot.name}] {self._name(symbol)} 진입 신호 — 최대 보유 종목 수 도달로 건너뜀",
                          ts=t_close)
                continue
            self._submit(bot, symbol, "buy", "entry_signal", t_close, market_open, detail, atr)
        bot.last_eval_ts = t_close
        self._save_bot(bot)

    def _submit(self, bot: Bot, symbol: str, side: str, reason: str, ts: int, market_open: bool,
                detail: dict | None = None, atr: float | None = None) -> None:
        if market_open:
            self._execute(bot, symbol, side, reason, ts, detail=detail, atr=atr)
            return
        if side == "buy" and self.risk.halted:
            return
        bot.deferred[symbol] = {"side": side, "reason": reason, "detail": detail, "atr": atr}
        self._log("info", "signal",
                  f"[{bot.name}] {self._name(symbol)} {REASON_LABELS.get(reason, reason)} — 장 마감, 다음 장 시작 시 주문",
                  ts=ts)

    # ------------------------------------------------------------------
    # 주문 집행
    # ------------------------------------------------------------------
    def _bot_equity(self, bot: Bot, ts: int) -> float:
        return bot.cash + sum(p.qty * self.feed.price(s, ts) for s, p in bot.positions.items())

    def _execute(self, bot: Bot, symbol: str, side: str, reason: str, ts: int, ref_price: float | None = None,
                 detail: dict | None = None, atr: float | None = None) -> bool:
        broker = self.brokers[bot.broker_id]
        rules = broker.rules
        name = self._name(symbol)
        label = REASON_LABELS.get(reason, reason)
        if side == "buy":
            if self.risk.halted:
                self._log("warn", "risk", f"[{bot.name}] {name} 진입 차단 — {self.risk.halt_reason}", ts=ts)
                return False
            if symbol in bot.positions:
                return False
            px = ref_price if ref_price is not None else self.feed.price(symbol, ts)
            fill_est = rules.round_price(px * (1.0 + rules.slippage_bps / 10_000.0), "up")
            budget = min(self._bot_equity(bot, ts) * bot.risk.position_size_pct / 100.0, bot.cash)
            budget = self.risk.cap_order(budget)
            qty = rules.round_qty(budget / (fill_est * (1.0 + rules.fee_rate)))
            if qty <= 0 or qty * fill_est < max(rules.min_order_krw, 1.0):
                self._log("warn", "order", f"[{bot.name}] {name} 매수 건너뜀 — 주문 가능 금액 부족", ts=ts)
                return False
            order = broker.place_order(symbol, "buy", qty, bot_id=bot.id, reason=reason, ts=ts, ref_price=ref_price)
            if not order.filled:
                self._log("warn", "order", f"[{bot.name}] {name} 매수 거부 — {order.message}", ts=ts)
                return False
            price = float(order.avg_fill_price)
            cost = order.amount + order.fee
            stop = price * (1.0 - bot.risk.stop_loss_pct / 100.0) if bot.risk.stop_loss_pct is not None else 0.0
            if bot.risk.atr_stop_mult is not None and atr is not None:
                stop = max(stop, price - bot.risk.atr_stop_mult * atr)
            take = price * (1.0 + bot.risk.take_profit_pct / 100.0) if bot.risk.take_profit_pct is not None else 0.0
            p = BotPosition(symbol=symbol, qty=order.filled_qty, cost=cost, entry_price=price, entry_ts=int(ts),
                            highest=price, stop_price=max(stop, 0.0), take_price=take)
            with self.db.transaction():
                bot.cash -= cost
                bot.fees += order.fee
                bot.positions[symbol] = p
                self._save_position(bot, p)
                self._save_bot(bot)
                self._record_trade(ts, broker.id, bot, order, reason, detail=detail)
            self._log("info", "order",
                      f"[{bot.name}] {name} 매수 {order.filled_qty:g} @ {price:,.0f} ({label})",
                      {"bot_id": bot.id, "symbol": symbol, "side": "buy"}, ts=ts)
            return True

        p = bot.positions.get(symbol)
        if p is None:
            return False
        order = broker.place_order(symbol, "sell", p.qty, bot_id=bot.id, reason=reason, ts=ts, ref_price=ref_price)
        if not order.filled:
            self._log("warn", "order", f"[{bot.name}] {name} 매도 거부 — {order.message}", ts=ts)
            return False
        proceeds = order.amount - order.fee - order.tax
        pnl = proceeds - p.cost
        pnl_pct = pnl / p.cost * 100.0 if p.cost else 0.0
        with self.db.transaction():
            bot.cash += proceeds
            bot.realized_pnl += pnl
            bot.fees += order.fee + order.tax
            bot.n_trades += 1
            bot.n_wins += pnl > 0
            del bot.positions[symbol]
            bot.since_exit[symbol] = 0
            self.db.execute("DELETE FROM bot_positions WHERE bot_id = ? AND symbol = ?", (bot.id, symbol))
            self._save_bot(bot)
            self._record_trade(ts, broker.id, bot, order, reason, pnl, pnl_pct, detail)
        self._log("info", "order",
                  f"[{bot.name}] {name} 매도 {order.filled_qty:g} @ {order.avg_fill_price:,.0f} "
                  f"({label}, 손익 {pnl:+,.0f}원 {pnl_pct:+.2f}%)",
                  {"bot_id": bot.id, "symbol": symbol, "side": "sell", "pnl": pnl}, ts=ts)
        return True

    # ------------------------------------------------------------------
    # 평가금액 기록·일일 손실 한도
    # ------------------------------------------------------------------
    def _equities(self, ts: int) -> dict[str, float]:
        out = {bid: b.balance(ts)["equity"] for bid, b in self.brokers.items()}
        out["total"] = sum(out.values())
        return out

    def _housekeeping(self, now: int) -> None:
        day = (now + KST_OFFSET) // DAY
        start = self.db.kv_get("engine.day_start")
        if start is None or start.get("day") != day:
            start = {"day": day, "equity": self._equities(now)}
            self.db.kv_set("engine.day_start", start)
            if self.risk.on_new_day(day):
                self._log("info", "risk", "날짜가 바뀌어 일일 손실 한도 정지를 해제했습니다", ts=now)
        real = time.monotonic()
        due = now - self._last_snapshot_sim >= self.SNAPSHOT_SIM_SEC or now < self._last_snapshot_sim
        if due and real - self._last_snapshot_real >= 2.0:
            self._last_snapshot_sim, self._last_snapshot_real = now, real
            eq = self._equities(now)
            rows = [(now, scope, value) for scope, value in eq.items()]
            rows += [(now, f"bot:{b.id}", self._bot_equity(b, now)) for b in self._bots.values()]
            with self.db.transaction():
                for row in rows:
                    self.db.execute("INSERT INTO equity (ts, scope, value) VALUES (?, ?, ?)", row)
            self._snapshots += 1
            if self._snapshots % 300 == 0:
                self._prune_equity()
            if self.risk.check_daily_loss(eq["total"], start["equity"].get("total", 0.0), day):
                self._log("warn", "risk", f"신규 진입 정지 — {self.risk.halt_reason}", ts=now)
                self._publish("bot")
        if real - self._last_clock_save >= 5.0:
            self._last_clock_save = real
            self.clock.save()

    def _prune_equity(self, keep: int = 6000) -> None:
        for row in self.db.query("SELECT scope, COUNT(*) AS n FROM equity GROUP BY scope HAVING n > ?", (keep,)):
            self.db.execute(
                "DELETE FROM equity WHERE rowid IN (SELECT rowid FROM equity WHERE scope = ? ORDER BY ts LIMIT ?) "
                "AND rowid % 2 = 0",
                (row["scope"], row["n"] // 2),
            )

    def equity_history(self, scope: str = "total", points: int = 300, since_ts: int | None = None) -> list:
        rows = self.db.query(
            "SELECT ts, value FROM equity WHERE scope = ? AND ts >= ? ORDER BY ts", (scope, since_ts or 0)
        )
        if len(rows) > points:
            step = len(rows) / points
            rows = [rows[int(i * step)] for i in range(points - 1)] + [rows[-1]]
        return [[r["ts"], round(r["value"], 2)] for r in rows]

    # ------------------------------------------------------------------
    # 봇 관리
    # ------------------------------------------------------------------
    def bots(self) -> list[Bot]:
        with self._lock:
            return list(self._bots.values())

    def get_bot(self, bot_id: str) -> Bot:
        bot = self._bots.get(bot_id)
        if bot is None:
            raise KeyError(f"봇을 찾을 수 없습니다: {bot_id}")
        return bot

    def unallocated_cash(self, broker_id: str) -> float:
        """봇에 배분되지 않은 계좌 현금."""
        broker = self.brokers[broker_id]
        allocated = sum(b.cash for b in self._bots.values() if b.broker_id == broker_id)
        return broker.balance()["available_cash"] - allocated

    def create_bot(
        self, name: str, spec: StrategySpec, symbols: list[str], capital: float,
        params: dict | None = None, timeframe: str | None = None, start: bool = False,
    ) -> Bot:
        with self._lock:
            try:
                validate_strategy(spec)
                resolved = spec.resolve_params(params)
                resolve_risk(spec, resolved)
            except StrategyError as e:
                raise EngineError(f"전략 오류: {e}") from None
            tf = timeframe or spec.timeframe
            try:
                tf_minutes(tf)
            except ValueError as e:
                raise EngineError(str(e)) from None
            symbols = list(dict.fromkeys(symbols))
            if not symbols:
                raise EngineError("종목을 하나 이상 선택하세요")
            try:
                kinds = {self.feed.info(s).kind for s in symbols}
            except KeyError as e:
                raise EngineError(str(e.args[0])) from None
            if len(kinds) != 1:
                raise EngineError("주식과 가상자산을 한 봇에 함께 넣을 수 없습니다")
            kind = kinds.pop()
            if spec.market not in ("any", kind):
                raise EngineError(f"이 전략은 {'가상자산' if spec.market == 'crypto' else '주식'} 전용입니다")
            broker = self._broker_for_kind(kind)
            capital = float(capital)
            if capital <= 0:
                raise EngineError("배분 자본은 0보다 커야 합니다")
            free = self.unallocated_cash(broker.id)
            if capital > free + 1e-6:
                raise EngineError(f"{broker.name} 배분 가능 현금 부족 (요청 {capital:,.0f}원, 가능 {max(free, 0):,.0f}원)")
            name = (name or spec.name).strip()[:60]
            now = self.clock.now()
            row = {
                "id": uuid.uuid4().hex[:10], "name": name, "broker": broker.id, "strategy_id": spec.id,
                "strategy_json": json.dumps(spec.to_json_dict(), ensure_ascii=False),
                "params_json": json.dumps(resolved), "symbols_json": json.dumps(symbols), "timeframe": tf,
                "capital": capital, "cash": capital, "realized_pnl": 0.0, "fees": 0.0, "n_trades": 0,
                "n_wins": 0, "status": "stopped", "created_ts": now, "started_ts": None, "last_eval_ts": None,
                "state_json": "{}",
            }
            cols = list(row)
            self.db.execute(
                f"INSERT INTO bots ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(row[c] for c in cols),
            )
            bot = Bot(row, [])
            self._bots[bot.id] = bot
            self._log("info", "bot", f"봇 생성: {name} ({broker.name}, {tf}, {len(symbols)}종목, {capital:,.0f}원)")
            if start:
                self.start_bot(bot.id)
            self._publish("bot")
            return bot

    def start_bot(self, bot_id: str) -> Bot:
        with self._lock:
            bot = self.get_bot(bot_id)
            if bot.status != "running":
                bot.status = "running"
                bot.started_ts = self.clock.now()
                self._save_bot(bot)
                self._log("info", "bot", f"봇 시작: {bot.name}")
                self._publish("bot")
            return bot

    def stop_bot(self, bot_id: str) -> Bot:
        with self._lock:
            bot = self.get_bot(bot_id)
            bot.deferred = {s: d for s, d in bot.deferred.items() if d["side"] == "sell"}
            if bot.status != "stopped":
                bot.status = "stopped"
                self._log("info", "bot", f"봇 정지: {bot.name}"
                          + (" (보유 종목의 손절·익절 보호는 유지)" if bot.positions else ""))
            self._save_bot(bot)
            self._publish("bot")
            return bot

    def liquidate_bot(self, bot_id: str, reason: str = "manual_exit") -> Bot:
        """봇의 보유 종목을 모두 시장가로 청산한다. 장이 닫혀 있으면 다음 장 시작 시 청산."""
        with self._lock:
            bot = self.get_bot(bot_id)
            broker = self.brokers[bot.broker_id]
            now = self.clock.now()
            for symbol in list(bot.positions):
                if broker.is_market_open(now):
                    self._execute(bot, symbol, "sell", reason, now)
                else:
                    bot.deferred[symbol] = {"side": "sell", "reason": reason, "detail": None, "atr": None}
                    self._log("info", "order", f"[{bot.name}] {self._name(symbol)} 청산 예약 — 다음 장 시작 시 매도")
            self._save_bot(bot)
            self._publish("bot")
            return bot

    def delete_bot(self, bot_id: str) -> None:
        with self._lock:
            bot = self.get_bot(bot_id)
            if bot.positions:
                raise EngineError("보유 종목이 있는 봇은 삭제할 수 없습니다. 먼저 청산하세요")
            with self.db.transaction():
                self.db.execute("DELETE FROM bots WHERE id = ?", (bot_id,))
                self.db.execute("DELETE FROM bot_positions WHERE bot_id = ?", (bot_id,))
                self.db.execute("DELETE FROM equity WHERE scope = ?", (f"bot:{bot_id}",))
            del self._bots[bot_id]
            self._log("info", "bot", f"봇 삭제: {bot.name}")
            self._publish("bot")

    # ------------------------------------------------------------------
    # 비상 정지·수동 주문·초기화
    # ------------------------------------------------------------------
    def kill_switch(self, liquidate: bool = False) -> None:
        """모든 봇을 멈추고 신규 진입을 막는다. liquidate=True면 보유 종목도 전량 청산."""
        with self._lock:
            self.risk.halt("kill", "비상 정지")
            for broker in self.brokers.values():
                for order in broker.open_orders():
                    broker.cancel_order(order.id, message="비상 정지로 취소")
            for bot in list(self._bots.values()):
                self.stop_bot(bot.id)
                if liquidate:
                    self.liquidate_bot(bot.id, "kill_switch")
            self._log("warn", "risk", "비상 정지 실행" + (" — 전량 청산" if liquidate else " — 보유 종목 유지"))
            self._publish("bot")

    def resume(self) -> None:
        with self._lock:
            self.risk.resume()
            self._log("info", "risk", "정지 해제 — 봇을 다시 시작하면 매매가 재개됩니다")
            self._publish("bot")

    def manual_order(self, broker_id: str, symbol: str, side: str, qty: float | None = None,
                     amount: float | None = None, type: str = "market", price: float | None = None) -> Order:
        with self._lock:
            broker = self.brokers.get(broker_id)
            if broker is None:
                raise EngineError(f"알 수 없는 브로커: {broker_id}")
            now = self.clock.now()
            try:
                px = float(price) if (type == "limit" and price) else broker.price(symbol, now)
            except KeyError as e:
                raise EngineError(str(e.args[0])) from None
            if qty is None:
                if not amount or amount <= 0:
                    raise EngineError("수량 또는 금액을 입력하세요")
                qty = broker.rules.round_qty(amount / (px * (1.0 + broker.rules.fee_rate + broker.rules.slippage_bps / 10_000.0)))
            qty = float(qty)
            bot_qty = sum(b.positions[symbol].qty for b in self._bots.values()
                          if b.broker_id == broker_id and symbol in b.positions)
            if side == "sell":
                free_qty = broker.balance(now)["positions"]
                have = next((p["qty"] for p in free_qty if p["symbol"] == symbol), 0.0) - bot_qty
                if qty > have + 1e-9:
                    raise EngineError(f"수동 매도 가능 수량 부족 (가능 {max(have, 0):g}). 봇이 보유한 수량은 봇에서 청산하세요")
            elif side == "buy":
                free = self.unallocated_cash(broker_id)
                if qty * px > free:
                    raise EngineError(f"봇에 배분되지 않은 현금이 부족합니다 (가능 {max(free, 0):,.0f}원)")
            order = broker.place_order(symbol, side, qty, type=type, price=price, reason="manual", ts=now)
            if order.status == "rejected":
                raise EngineError(order.message)
            if order.filled:
                self._record_trade(now, broker_id, None, order, "manual")
            self._log("info", "order",
                      f"수동 주문: {self._name(symbol)} {'매수' if side == 'buy' else '매도'} {order.qty:g} "
                      + (f"@ {order.avg_fill_price:,.0f} 체결" if order.filled else f"지정가 {order.price:,.0f} 접수"))
            return order

    def cancel_order(self, order_id: str) -> Order:
        with self._lock:
            for broker in self.brokers.values():
                try:
                    order = broker.cancel_order(order_id)
                except KeyError:
                    continue
                self._log("info", "order", f"주문 취소: {self._name(order.symbol)}")
                return order
            raise EngineError("취소할 수 있는 미체결 주문이 아닙니다")

    def set_speed(self, speed: float) -> None:
        with self._lock:
            self.clock.set_speed(speed)
            self._log("info", "engine", f"가상 시장 배속 변경: {speed:g}배")

    def reset_virtual(self) -> None:
        """가상 계좌·봇·거래 기록을 모두 지우고 현재 시각·1배속으로 되돌린다."""
        with self._lock:
            self.db.reset_trading()
            self.clock.reset()
            for broker in self.brokers.values():
                if hasattr(broker, "reset"):
                    broker.reset()
            self._bots.clear()
            self._last_idx.clear()
            self._last_snapshot_sim = 0
            self.risk.reload()
            self._log("info", "engine", "가상 계좌를 초기화했습니다")
            self._publish("bot")

    # ------------------------------------------------------------------
    # 조회
    # ------------------------------------------------------------------
    def bot_view(self, bot: Bot, ts: int | None = None, detail: bool = False) -> dict:
        with self._lock:  # 엔진 스레드가 포지션을 바꾸는 중에 읽지 않도록
            return self._bot_view(bot, ts, detail)

    def _bot_view(self, bot: Bot, ts: int | None, detail: bool) -> dict:
        ts = int(ts if ts is not None else self.clock.now())
        positions = []
        value = 0.0
        for symbol, p in bot.positions.items():
            px = self.feed.price(symbol, ts)
            v = p.qty * px
            value += v
            stop = p.stop_price
            if bot.risk.trailing_stop_pct is not None:
                stop = max(stop, p.highest * (1.0 - bot.risk.trailing_stop_pct / 100.0))
            positions.append({
                "symbol": symbol, "name": self._name(symbol), "qty": p.qty, "entry_price": p.entry_price,
                "entry_ts": p.entry_ts, "price": px, "value": v, "pnl": v - p.cost,
                "pnl_pct": (v / p.cost - 1.0) * 100.0 if p.cost else 0.0,
                "stop_price": stop or None, "take_price": p.take_price or None, "bars_held": p.bars_held,
            })
        equity = bot.cash + value
        view = {
            "id": bot.id, "name": bot.name, "broker": bot.broker_id, "strategy_id": bot.strategy_id,
            "strategy_name": bot.spec.name, "timeframe": bot.timeframe, "symbols": bot.symbols,
            "status": bot.status, "capital": bot.capital, "cash": bot.cash, "equity": equity,
            "pnl": equity - bot.capital, "pnl_pct": (equity / bot.capital - 1.0) * 100.0 if bot.capital else 0.0,
            "realized_pnl": bot.realized_pnl, "fees": bot.fees, "n_trades": bot.n_trades,
            "win_rate_pct": bot.n_wins / bot.n_trades * 100.0 if bot.n_trades else None,
            "positions": positions, "created_ts": bot.created_ts, "started_ts": bot.started_ts,
            "last_eval_ts": bot.last_eval_ts,
            "deferred": [{"symbol": s, "name": self._name(s), "side": d["side"], "reason": d["reason"]}
                         for s, d in bot.deferred.items()],
        }
        if detail:
            view["params"] = bot.params
            view["strategy"] = bot.spec.to_json_dict()
            view["symbol_names"] = {s: self._name(s) for s in bot.symbols}
        return view

    def summary(self) -> dict:
        with self._lock:
            now = self.clock.now()
            day_start = (self.db.kv_get("engine.day_start") or {}).get("equity", {})
            accounts = []
            total_equity = total_initial = 0.0
            for bid, broker in self.brokers.items():
                bal = broker.balance(now)
                bots = [b for b in self._bots.values() if b.broker_id == bid]
                allocated = sum(b.cash for b in bots)
                for p in bal["positions"]:
                    p["name"] = self._name(p["symbol"])
                    p["bot_qty"] = sum(b.positions[p["symbol"]].qty for b in bots if p["symbol"] in b.positions)
                start = day_start.get(bid, bal["equity"])
                accounts.append({
                    "broker": bid, "name": broker.name, "kind": broker.kind, "mode": broker.mode,
                    "market_open": broker.is_market_open(now), "cash": bal["cash"], "equity": bal["equity"],
                    "initial_cash": bal["initial_cash"], "pnl": bal["equity"] - bal["initial_cash"],
                    "pnl_pct": (bal["equity"] / bal["initial_cash"] - 1.0) * 100.0 if bal["initial_cash"] else 0.0,
                    "day_pnl": bal["equity"] - start,
                    "day_pnl_pct": (bal["equity"] / start - 1.0) * 100.0 if start else 0.0,
                    "positions": bal["positions"], "allocated_cash": allocated,
                    "unallocated_cash": bal["available_cash"] - allocated,
                    "open_orders": len(broker.open_orders()),
                })
                total_equity += bal["equity"]
                total_initial += bal["initial_cash"]
            start_total = day_start.get("total", total_equity)
            return {
                "now": now,
                "now_text": fmt_kst(now, "%Y-%m-%d %H:%M:%S"),
                "clock": {"speed": self.clock.speed, "offset": round(self.clock.offset())},
                "engine": {"running": self.running, "lagging": self.lagging, "error": self.last_error,
                           **self.risk.state()},
                "total": {
                    "equity": total_equity, "initial": total_initial, "pnl": total_equity - total_initial,
                    "pnl_pct": (total_equity / total_initial - 1.0) * 100.0 if total_initial else 0.0,
                    "day_pnl": total_equity - start_total,
                    "day_pnl_pct": (total_equity / start_total - 1.0) * 100.0 if start_total else 0.0,
                },
                "accounts": accounts,
                "bots": [self.bot_view(b, now) for b in self._bots.values()],
            }
