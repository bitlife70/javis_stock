import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 2026-11-30(월) 09:00 KST — 주식·가상자산 모두 거래 가능한 시각
MONDAY_OPEN = 1795996800


@pytest.fixture(scope="session")
def feed():
    from javis.data.simfeed import SimFeed

    return SimFeed()


@pytest.fixture(scope="session")
def store():
    from javis.strategy.store import StrategyStore

    return StrategyStore(ROOT / "strategies")


@pytest.fixture
def now():
    return MONDAY_OPEN
