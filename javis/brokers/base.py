"""브로커(주문 집행) 인터페이스.

엔진은 이 인터페이스만 사용한다. 지금은 가상 체결(`PaperBroker`) 구현체를 쓰고,
실제 API 연결 시 같은 인터페이스의 실거래 구현체로 바꾸면 엔진·전략·UI는 그대로 동작한다.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass

from javis.brokers.rules import MarketRules


@dataclass
class Order:
    id: str
    broker: str
    symbol: str
    side: str  # buy | sell
    type: str  # market | limit
    qty: float
    price: float | None  # 지정가
    status: str  # open | filled | cancelled | rejected
    filled_qty: float = 0.0
    avg_fill_price: float | None = None
    fee: float = 0.0
    tax: float = 0.0
    created_ts: int = 0
    updated_ts: int = 0
    bot_id: str | None = None
    reason: str = ""
    message: str = ""
    last_idx: int | None = None

    @property
    def filled(self) -> bool:
        return self.status == "filled"

    @property
    def amount(self) -> float:
        return self.filled_qty * (self.avg_fill_price or 0.0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("last_idx", None)
        return d


class Broker(ABC):
    id: str  # kis | upbit
    name: str
    kind: str  # stock | crypto
    mode: str  # virtual | live
    rules: MarketRules

    @abstractmethod
    def is_market_open(self, ts: int) -> bool: ...

    @abstractmethod
    def price(self, symbol: str, ts: int | None = None) -> float: ...

    @abstractmethod
    def balance(self, ts: int | None = None) -> dict:
        """{"cash", "equity", "initial_cash", "positions": [{symbol, qty, avg_price, price, value, pnl, pnl_pct}]}"""

    @abstractmethod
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
        """주문을 낸다. 거부되면 예외 대신 status="rejected"와 message를 담아 돌려준다.

        ref_price는 가상 체결 전용 힌트(트리거가 발생한 가격)이며 실거래 구현체는 무시한다.
        """

    @abstractmethod
    def cancel_order(self, order_id: str, ts: int | None = None) -> Order: ...

    @abstractmethod
    def open_orders(self) -> list[Order]: ...

    @abstractmethod
    def sync(self, ts: int) -> list[Order]:
        """미체결 주문 상태를 갱신하고, 새로 체결된 주문을 돌려준다."""
