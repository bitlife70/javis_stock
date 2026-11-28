"""시세 데이터 인터페이스와 종목 유니버스.

엔진·백테스터·API는 `MarketData` 인터페이스에만 의존한다. 지금은 가상 시세(`SimFeed`)가
구현체이고, 실제 API 연결 시 한국투자증권/업비트 시세 조회 구현체로 교체하면 된다.
"""

from __future__ import annotations

import zlib
from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np
import pandas as pd

CANDLE_COLUMNS = ["ts", "open", "high", "low", "close", "volume", "day", "bar_in_day"]


@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    name: str
    market: str  # KOSPI | KOSDAQ | KRW(업비트 원화마켓)
    kind: str  # stock | crypto
    base_price: float  # 가상 시세의 기준 가격
    daily_vol: float  # 가상 시세의 일간 변동성(로그수익률 표준편차)
    minute_volume: float  # 가상 시세의 분당 평균 거래량

    @property
    def seed(self) -> int:
        return zlib.crc32(self.symbol.encode("utf-8"))

    @property
    def broker(self) -> str:
        return "kis" if self.kind == "stock" else "upbit"

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "market": self.market,
            "kind": self.kind,
            "broker": self.broker,
        }


# 가상 모드에서 쓰는 종목 유니버스. 가격·변동성은 그럴듯한 가상 값이며 실제 시세가 아니다.
UNIVERSE: list[SymbolInfo] = [
    SymbolInfo("005930", "삼성전자", "KOSPI", "stock", 72_000, 0.017, 38_000),
    SymbolInfo("000660", "SK하이닉스", "KOSPI", "stock", 185_000, 0.024, 9_000),
    SymbolInfo("373220", "LG에너지솔루션", "KOSPI", "stock", 380_000, 0.023, 700),
    SymbolInfo("005380", "현대차", "KOSPI", "stock", 235_000, 0.019, 1_800),
    SymbolInfo("035420", "NAVER", "KOSPI", "stock", 198_000, 0.021, 2_200),
    SymbolInfo("105560", "KB금융", "KOSPI", "stock", 88_000, 0.018, 3_500),
    SymbolInfo("068270", "셀트리온", "KOSPI", "stock", 176_000, 0.021, 1_600),
    SymbolInfo("005490", "POSCO홀딩스", "KOSPI", "stock", 345_000, 0.022, 900),
    SymbolInfo("247540", "에코프로비엠", "KOSDAQ", "stock", 168_000, 0.034, 1_900),
    SymbolInfo("086520", "에코프로", "KOSDAQ", "stock", 78_000, 0.036, 4_200),
    SymbolInfo("196170", "알테오젠", "KOSDAQ", "stock", 310_000, 0.035, 1_100),
    SymbolInfo("028300", "HLB", "KOSDAQ", "stock", 64_000, 0.037, 4_800),
    SymbolInfo("035900", "JYP Ent.", "KOSDAQ", "stock", 71_000, 0.028, 1_500),
    SymbolInfo("293490", "카카오게임즈", "KOSDAQ", "stock", 17_500, 0.027, 3_900),
    SymbolInfo("KRW-BTC", "비트코인", "KRW", "crypto", 138_000_000, 0.024, 2.1),
    SymbolInfo("KRW-ETH", "이더리움", "KRW", "crypto", 4_900_000, 0.031, 26.0),
    SymbolInfo("KRW-XRP", "리플", "KRW", "crypto", 3_200, 0.040, 95_000),
    SymbolInfo("KRW-SOL", "솔라나", "KRW", "crypto", 265_000, 0.042, 420),
    SymbolInfo("KRW-DOGE", "도지코인", "KRW", "crypto", 310, 0.047, 520_000),
    SymbolInfo("KRW-ADA", "에이다", "KRW", "crypto", 1_150, 0.043, 180_000),
]


class MarketData(ABC):
    """시세 공급자 인터페이스."""

    source: str = ""  # "sim" | "live"

    @abstractmethod
    def symbols(self, kind: str | None = None) -> list[SymbolInfo]: ...

    @abstractmethod
    def info(self, symbol: str) -> SymbolInfo: ...

    @abstractmethod
    def candles(
        self, symbol: str, tf: str, end_ts: int, count: int, include_forming: bool = False
    ) -> pd.DataFrame:
        """end_ts 시점까지 마감된 최근 count개 봉. 컬럼은 CANDLE_COLUMNS."""

    @abstractmethod
    def minute_bars(self, symbol: str, i0: int, i1: int) -> dict[str, np.ndarray]:
        """1분봉 인덱스 구간 [i0, i1)의 OHLCV 배열."""

    @abstractmethod
    def price(self, symbol: str, ts: int) -> float:
        """ts 시점의 현재가 (장 마감 중이면 직전 종가)."""

    @abstractmethod
    def quote(self, symbol: str, ts: int) -> dict:
        """현재가·전일 종가·당일 시고저·거래량."""
