"""한국투자증권(KIS) 국내주식 브로커.

현재는 가상 연결(`KISBroker`)만 동작한다. 실제 연결 시 `KISLiveBroker`에 아래를 구현한다
(경로·TR ID·필드는 KIS Developers 공식 문서로 확인할 것).

  - 인증: 앱키/시크릿으로 접근 토큰 발급 (POST /oauth2/tokenP), 만료 전 갱신
  - 시세: 현재가, 일봉·분봉 조회 → `MarketData` 구현체에서 사용
  - 주문: 현금 매수/매도, 정정·취소 (모의투자와 실전의 도메인·TR ID가 다름)
  - 잔고: 예수금·보유 종목 조회 → `balance()`
  - 체결 확인: 주문 체결 조회 또는 실시간 체결 통보(WebSocket) → `sync()`
  - 유의: 초당 호출 제한, 장 운영 시간·휴장일, 호가단위, 미수 방지(주문 가능 금액 조회)
"""

from __future__ import annotations

from javis.brokers.base import Broker
from javis.brokers.paper import PaperBroker
from javis.brokers.rules import KIS_RULES, MarketRules
from javis.data.market import MarketData
from javis.storage.db import Database


class KISBroker(PaperBroker):
    """한국투자증권 가상 연결: 실제 주문 없이 가상 시세로 체결을 흉내 낸다."""

    def __init__(self, db: Database, feed: MarketData, clock, initial_cash: float, rules: MarketRules = KIS_RULES):
        super().__init__("kis", "한국투자증권", rules, db, feed, clock, initial_cash)


class KISLiveBroker(Broker):
    """한국투자증권 실제 API 연결 (미구현)."""

    id = "kis"
    name = "한국투자증권"
    kind = "stock"
    mode = "live"
    rules = KIS_RULES

    def __init__(self, app_key: str, app_secret: str, account_no: str, paper: bool = True):
        raise NotImplementedError(
            "한국투자증권 실제 API 연결은 아직 구현되지 않았습니다. javis/brokers/kis.py 상단의 구현 항목을 참고하세요."
        )
