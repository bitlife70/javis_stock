from javis.brokers.base import Broker, Order
from javis.brokers.kis import KISBroker
from javis.brokers.paper import PaperBroker
from javis.brokers.upbit import UpbitBroker

__all__ = ["Broker", "Order", "PaperBroker", "KISBroker", "UpbitBroker", "create_brokers"]


def create_brokers(db, feed, clock, kis_cash: float, upbit_cash: float) -> dict[str, Broker]:
    """가상 연결 브로커 묶음. 실제 API 연결 시 여기서 실거래 구현체로 교체한다."""
    return {
        "kis": KISBroker(db, feed, clock, kis_cash),
        "upbit": UpbitBroker(db, feed, clock, upbit_cash),
    }
