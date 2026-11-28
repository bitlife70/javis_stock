"""업비트(Upbit) 원화마켓 브로커.

현재는 가상 연결(`UpbitBroker`)만 동작한다. 실제 연결 시 `UpbitLiveBroker`에 아래를 구현한다
(요청 형식·제한은 업비트 Open API 공식 문서로 확인할 것).

  - 인증: Access/Secret 키로 서명한 JWT를 Authorization 헤더에 실어 보냄(주문은 query_hash 포함)
  - 시세: 현재가(ticker), 분/일 캔들 조회 → `MarketData` 구현체에서 사용
  - 주문: 시장가 매수는 금액 기준, 시장가 매도는 수량 기준 → `place_order()`에서 변환
  - 잔고: 계좌 조회 → `balance()`
  - 체결 확인: 주문 조회 또는 WebSocket 내 주문/체결 스트림 → `sync()`
  - 유의: 요청 수 제한, 최소 주문 금액, 호가단위, 입출금·거래 유의 종목
"""

from __future__ import annotations

from javis.brokers.base import Broker
from javis.brokers.paper import PaperBroker
from javis.brokers.rules import UPBIT_RULES, MarketRules
from javis.data.market import MarketData
from javis.storage.db import Database


class UpbitBroker(PaperBroker):
    """업비트 가상 연결: 실제 주문 없이 가상 시세로 체결을 흉내 낸다."""

    def __init__(self, db: Database, feed: MarketData, clock, initial_cash: float, rules: MarketRules = UPBIT_RULES):
        super().__init__("upbit", "업비트", rules, db, feed, clock, initial_cash)


class UpbitLiveBroker(Broker):
    """업비트 실제 API 연결 (미구현)."""

    id = "upbit"
    name = "업비트"
    kind = "crypto"
    mode = "live"
    rules = UPBIT_RULES

    def __init__(self, access_key: str, secret_key: str):
        raise NotImplementedError(
            "업비트 실제 API 연결은 아직 구현되지 않았습니다. javis/brokers/upbit.py 상단의 구현 항목을 참고하세요."
        )
