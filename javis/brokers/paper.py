"""가상 체결 브로커.

시세 공급자의 가격으로 주문을 체결하고 예수금·보유 수량·수수료·세금을 실제처럼 계산한다.
한국투자증권·업비트 가상 연결이 모두 이 클래스를 시장 규칙만 바꿔서 쓴다.
"""

from __future__ import annotations

import threading
import uuid

from javis.brokers.base import Broker, Order
from javis.brokers.rules import MarketRules
from javis.data.market import MarketData
from javis.storage.db import Database

_EPS = 1e-9
_ORDER_COLS = (
    "id", "broker", "symbol", "side", "type", "qty", "price", "status", "filled_qty", "avg_fill_price",
    "fee", "tax", "created_ts", "updated_ts", "bot_id", "reason", "message", "last_idx",
)


class PaperBroker(Broker):
    mode = "virtual"

    def __init__(
        self,
        broker_id: str,
        name: str,
        rules: MarketRules,
        db: Database,
        feed: MarketData,
        clock,
        initial_cash: float,
    ):
        self.id = broker_id
        self.name = name
        self.rules = rules
        self.kind = rules.kind
        self.db = db
        self.feed = feed
        self.clock = clock
        self.default_cash = float(initial_cash)
        self._lock = threading.RLock()
        self._load()

    # --- 상태 ---------------------------------------------------------------
    def _load(self) -> None:
        row = self.db.one("SELECT cash, initial_cash FROM accounts WHERE broker = ?", (self.id,))
        if row is None:
            self.db.execute(
                "INSERT INTO accounts (broker, cash, initial_cash) VALUES (?, ?, ?)",
                (self.id, self.default_cash, self.default_cash),
            )
            row = {"cash": self.default_cash, "initial_cash": self.default_cash}
        self.cash = float(row["cash"])
        self.initial_cash = float(row["initial_cash"])
        self.positions: dict[str, dict] = {
            r["symbol"]: {"qty": float(r["qty"]), "avg_price": float(r["avg_price"])}
            for r in self.db.query("SELECT symbol, qty, avg_price FROM positions WHERE broker = ?", (self.id,))
        }
        self._open: dict[str, Order] = {
            r["id"]: Order(**{k: r[k] for k in _ORDER_COLS})
            for r in self.db.query("SELECT * FROM orders WHERE broker = ? AND status = 'open'", (self.id,))
        }

    def reset(self, initial_cash: float | None = None) -> None:
        """가상 계좌를 초기 상태로 되돌린다 (DB의 계좌·포지션·주문 행은 호출자가 비운다)."""
        with self._lock:
            if initial_cash is not None:
                self.default_cash = float(initial_cash)
            self._load()

    def _now(self, ts: int | None) -> int:
        return int(ts if ts is not None else self.clock.now())

    def is_market_open(self, ts: int) -> bool:
        return self.rules.calendar.is_open(int(ts))

    def price(self, symbol: str, ts: int | None = None) -> float:
        return self.feed.price(symbol, self._now(ts))

    def position_qty(self, symbol: str) -> float:
        p = self.positions.get(symbol)
        return p["qty"] if p else 0.0

    def _locked(self) -> tuple[float, dict[str, float]]:
        """미체결 지정가 주문에 묶인 (현금, {종목: 수량})."""
        cash = 0.0
        qty: dict[str, float] = {}
        for o in self._open.values():
            remaining = o.qty - o.filled_qty
            if o.side == "buy":
                cash += remaining * (o.price or 0.0) * (1.0 + self.rules.fee_rate)
            else:
                qty[o.symbol] = qty.get(o.symbol, 0.0) + remaining
        return cash, qty

    def available_cash(self) -> float:
        with self._lock:
            return self.cash - self._locked()[0]

    def balance(self, ts: int | None = None) -> dict:
        now = self._now(ts)
        with self._lock:
            positions = []
            value = 0.0
            for symbol, p in sorted(self.positions.items()):
                px = self.feed.price(symbol, now)
                v = p["qty"] * px
                cost = p["qty"] * p["avg_price"]
                value += v
                positions.append(
                    {
                        "symbol": symbol, "qty": p["qty"], "avg_price": p["avg_price"], "price": px,
                        "value": v, "pnl": v - cost, "pnl_pct": (v / cost - 1.0) * 100.0 if cost else 0.0,
                    }
                )
            return {
                "cash": self.cash,
                "available_cash": self.cash - self._locked()[0],
                "equity": self.cash + value,
                "initial_cash": self.initial_cash,
                "positions": positions,
            }

    # --- 주문 ---------------------------------------------------------------
    def _save_order(self, o: Order) -> None:
        self.db.execute(
            f"INSERT OR REPLACE INTO orders ({', '.join(_ORDER_COLS)}) VALUES ({', '.join('?' * len(_ORDER_COLS))})",
            tuple(getattr(o, k) for k in _ORDER_COLS),
        )

    def _reject(self, o: Order, message: str) -> Order:
        o.status = "rejected"
        o.message = message
        self._save_order(o)
        return o

    def place_order(
        self,
        symbol: str,
        side: str,
        qty: float,
        type: str = "market",
        price: float | None = None,
        bot_id: str | None = None,
        reason: str = "",
        ts: int | None = None,
        ref_price: float | None = None,
    ) -> Order:
        now = self._now(ts)
        with self._lock:
            o = Order(
                id=f"{self.id}-{uuid.uuid4().hex[:12]}", broker=self.id, symbol=symbol, side=side, type=type,
                qty=float(qty or 0.0), price=price, status="open", created_ts=now, updated_ts=now,
                bot_id=bot_id, reason=reason,
            )
            try:
                info = self.feed.info(symbol)
            except KeyError:
                return self._reject(o, f"알 수 없는 종목: {symbol}")
            if info.kind != self.kind:
                return self._reject(o, f"{self.name}에서 거래할 수 없는 종목입니다: {symbol}")
            if side not in ("buy", "sell") or type not in ("market", "limit"):
                return self._reject(o, "주문 구분이 올바르지 않습니다")
            o.qty = self.rules.round_qty(o.qty)
            if o.qty <= 0:
                return self._reject(o, "주문 수량이 0입니다")
            if not self.is_market_open(now):
                return self._reject(o, "장 운영 시간이 아닙니다")

            market_px = float(ref_price) if ref_price is not None else self.feed.price(symbol, now)
            if type == "limit":
                if price is None or price <= 0:
                    return self._reject(o, "지정가를 입력하세요")
                o.price = self.rules.round_price(float(price))
                check_px = o.price
            else:
                o.price = None
                slip = self.rules.slippage_bps / 10_000.0
                check_px = (
                    self.rules.round_price(market_px * (1.0 + slip), "up")
                    if side == "buy"
                    else self.rules.round_price(market_px * (1.0 - slip), "down")
                )
            amount = o.qty * check_px
            if amount < self.rules.min_order_krw:
                return self._reject(o, f"최소 주문 금액({self.rules.min_order_krw:,.0f}원) 미만입니다")
            locked_cash, locked_qty = self._locked()
            if side == "buy":
                need = amount * (1.0 + self.rules.fee_rate)
                if need > self.cash - locked_cash + 1e-6:
                    return self._reject(o, f"주문 가능 금액 부족 (필요 {need:,.0f}원, 가능 {self.cash - locked_cash:,.0f}원)")
            else:
                have = self.position_qty(symbol) - locked_qty.get(symbol, 0.0)
                if o.qty > have + _EPS:
                    return self._reject(o, f"매도 가능 수량 부족 (보유 {have:g})")

            if type == "market":
                return self._fill(o, check_px, now)
            # 지정가: 즉시 체결 가능한 가격이면 현재가로 체결
            if (side == "buy" and o.price >= market_px) or (side == "sell" and o.price <= market_px):
                return self._fill(o, market_px, now)
            o.last_idx = self.rules.calendar.closed_count(now)
            self._open[o.id] = o
            self._save_order(o)
            return o

    def _fill(self, o: Order, price: float, ts: int) -> Order:
        amount = o.qty * price
        fee = amount * self.rules.fee_rate
        tax = amount * self.rules.sell_tax_rate if o.side == "sell" else 0.0
        with self.db.transaction():
            if o.side == "buy":
                self.cash -= amount + fee
                p = self.positions.get(o.symbol)
                if p is None:
                    self.positions[o.symbol] = {"qty": o.qty, "avg_price": price}
                else:
                    total = p["qty"] + o.qty
                    p["avg_price"] = (p["qty"] * p["avg_price"] + amount) / total
                    p["qty"] = total
            else:
                self.cash += amount - fee - tax
                p = self.positions[o.symbol]
                p["qty"] -= o.qty
                if p["qty"] <= _EPS:
                    del self.positions[o.symbol]
            p = self.positions.get(o.symbol)
            if p is None:
                self.db.execute("DELETE FROM positions WHERE broker = ? AND symbol = ?", (self.id, o.symbol))
            else:
                self.db.execute(
                    "INSERT OR REPLACE INTO positions (broker, symbol, qty, avg_price) VALUES (?, ?, ?, ?)",
                    (self.id, o.symbol, p["qty"], p["avg_price"]),
                )
            self.db.execute("UPDATE accounts SET cash = ? WHERE broker = ?", (self.cash, self.id))
            o.status = "filled"
            o.filled_qty = o.qty
            o.avg_fill_price = price
            o.fee = fee
            o.tax = tax
            o.updated_ts = int(ts)
            self._open.pop(o.id, None)
            self._save_order(o)
        return o

    def cancel_order(self, order_id: str, ts: int | None = None, message: str = "사용자 취소") -> Order:
        with self._lock:
            o = self._open.pop(order_id, None)
            if o is None:
                raise KeyError(f"미체결 주문이 아닙니다: {order_id}")
            o.status = "cancelled"
            o.message = message
            o.updated_ts = self._now(ts)
            self._save_order(o)
            return o

    def open_orders(self) -> list[Order]:
        with self._lock:
            return sorted(self._open.values(), key=lambda o: o.created_ts)

    def sync(self, ts: int) -> list[Order]:
        """미체결 지정가 주문을 그동안의 1분봉과 대조해 체결/만료 처리한다."""
        with self._lock:
            if not self._open:
                return []
            cal = self.rules.calendar
            n_closed = cal.closed_count(int(ts))
            filled: list[Order] = []
            for o in list(self._open.values()):
                start = o.last_idx if o.last_idx is not None else n_closed
                if n_closed <= start:
                    continue
                bars = self.feed.minute_bars(o.symbol, start, n_closed)
                order_day = int(cal.day_of_idx(cal.closed_count(o.created_ts)))
                done = False
                for k in range(n_closed - start):
                    idx = start + k
                    if self.kind == "stock" and int(cal.day_of_idx(idx)) != order_day:
                        # 주식 지정가 주문은 당일 유효
                        self.cancel_order(o.id, ts=int(cal.idx_to_ts(idx)), message="장 마감으로 미체결 취소")
                        done = True
                        break
                    open_, high, low = float(bars["open"][k]), float(bars["high"][k]), float(bars["low"][k])
                    if o.side == "buy" and low <= o.price:
                        filled.append(self._fill(o, min(o.price, open_), cal.bar_close_ts(idx)))
                        done = True
                        break
                    if o.side == "sell" and high >= o.price:
                        filled.append(self._fill(o, max(o.price, open_), cal.bar_close_ts(idx)))
                        done = True
                        break
                if not done:
                    if self.kind == "stock" and not cal.is_open(int(ts)) and int(cal.day_of_idx(n_closed)) != order_day:
                        self.cancel_order(o.id, ts=int(ts), message="장 마감으로 미체결 취소")
                        continue
                    o.last_idx = n_closed
                    self.db.execute("UPDATE orders SET last_idx = ? WHERE id = ?", (n_closed, o.id))
            return filled
