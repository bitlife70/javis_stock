"""시장별 거래 규칙: 호가단위, 수수료·세금, 주문 단위.

수수료·세율·호가단위는 제도/약관 변경으로 바뀔 수 있다. 실계좌 연결 전에
증권사·거래소 공지와 대조해 `MarketRules` 값을 확인할 것.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from javis.timeutil import CRYPTO_CAL, STOCK_CAL, Calendar

# (가격 상한 미만, 호가단위). 마지막 항목은 그 이상 전부.
_KRX_TICKS = [
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
    (math.inf, 1_000),
]

_UPBIT_KRW_TICKS = [
    (0.1, 0.00001),
    (1, 0.0001),
    (10, 0.001),
    (100, 0.01),
    (1_000, 0.1),
    (10_000, 1),
    (100_000, 10),
    (500_000, 50),
    (1_000_000, 100),
    (2_000_000, 500),
    (math.inf, 1_000),
]


def _tick_of(price: float, table) -> float:
    for limit, tick in table:
        if price < limit:
            return tick
    return table[-1][1]


def _round_array(prices: np.ndarray, table) -> np.ndarray:
    prices = np.asarray(prices, dtype=np.float64)
    ticks = np.full(prices.shape, table[-1][1], dtype=np.float64)
    for limit, tick in reversed(table[:-1]):
        ticks = np.where(prices < limit, tick, ticks)
    out = np.round(prices / ticks) * ticks
    return np.round(np.maximum(out, ticks), 8)


@dataclass(frozen=True)
class MarketRules:
    kind: str  # "stock" | "crypto"
    fee_rate: float  # 매수·매도 수수료율
    sell_tax_rate: float  # 매도 시 거래세율 (주식)
    slippage_bps: float  # 시장가 체결 슬리피지 가정 (bp)
    min_order_krw: float  # 최소 주문 금액
    qty_step: float  # 주문 수량 단위
    tick_table: tuple

    @property
    def calendar(self) -> Calendar:
        return STOCK_CAL if self.kind == "stock" else CRYPTO_CAL

    def tick(self, price: float) -> float:
        return _tick_of(price, self.tick_table)

    def round_price(self, price: float, mode: str = "nearest") -> float:
        """호가단위에 맞춘다. mode: nearest | up | down"""
        tick = self.tick(price)
        q = price / tick
        if mode == "up":
            n = math.ceil(q - 1e-9)
        elif mode == "down":
            n = math.floor(q + 1e-9)
        else:
            n = round(q)
        return round(max(n, 1) * tick, 8)

    def round_prices(self, prices: np.ndarray) -> np.ndarray:
        return _round_array(prices, self.tick_table)

    def round_qty(self, qty: float) -> float:
        """주문 수량 단위로 내림."""
        if qty <= 0:
            return 0.0
        steps = math.floor(qty / self.qty_step + 1e-9)
        return round(steps * self.qty_step, 8)

    def with_overrides(self, **kw) -> "MarketRules":
        return replace(self, **{k: v for k, v in kw.items() if v is not None})


# 한국투자증권 국내주식(KOSPI/KOSDAQ). 수수료는 계좌 유형별로 다르며(온라인 약 0.015% 내외),
# 매도 시 증권거래세(+농특세)가 붙는다. 기본값은 보수적으로 0.20%로 둔다.
KIS_RULES = MarketRules(
    kind="stock",
    fee_rate=0.00015,
    sell_tax_rate=0.0020,
    slippage_bps=5.0,
    min_order_krw=0.0,
    qty_step=1.0,
    tick_table=tuple(_KRX_TICKS),
)

# 업비트 KRW 마켓: 수수료 0.05%, 최소 주문 5,000원.
UPBIT_RULES = MarketRules(
    kind="crypto",
    fee_rate=0.0005,
    sell_tax_rate=0.0,
    slippage_bps=5.0,
    min_order_krw=5_000.0,
    qty_step=1e-8,
    tick_table=tuple(_UPBIT_KRW_TICKS),
)


def rules_for(kind: str) -> MarketRules:
    if kind == "stock":
        return KIS_RULES
    if kind == "crypto":
        return UPBIT_RULES
    raise ValueError(f"알 수 없는 시장 종류: {kind!r}")
