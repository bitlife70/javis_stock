"""시간·타임프레임·장 운영 캘린더.

모든 시각은 UTC epoch 초(int)로 다루고, 표시는 KST(UTC+9, 서머타임 없음)로 한다.

캘린더는 "1분봉 인덱스" 공간을 정의한다.
  - 가상자산: 24시간 연속. idx = epoch 분. 일봉 경계는 09:00 KST(UTC 00:00, 업비트 기준).
  - 주식: 평일 09:00~15:30 KST 정규장만 센다(하루 390분). 주말·장외 시간은 인덱스에 없다.
    (공휴일은 가상 모드에서 모델링하지 않는다.)
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import numpy as np

KST = timezone(timedelta(hours=9))
KST_OFFSET = 9 * 3600
DAY = 86400

TIMEFRAMES: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "10m": 10,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}


def tf_minutes(tf: str) -> int:
    try:
        return TIMEFRAMES[tf]
    except KeyError:
        raise ValueError(f"지원하지 않는 타임프레임: {tf!r} (가능: {', '.join(TIMEFRAMES)})") from None


def now_ts() -> int:
    return int(time.time())


def fmt_kst(ts: float | int | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    if ts is None:
        return "-"
    return datetime.fromtimestamp(int(ts), KST).strftime(fmt)


def kst_day_start(ts: int) -> int:
    """ts가 속한 KST 날짜의 00:00 시각(epoch 초)."""
    return (int(ts) + KST_OFFSET) // DAY * DAY - KST_OFFSET


class Calendar:
    """타임스탬프 ↔ 1분봉 인덱스 변환과 타임프레임 버킷 계산."""

    kind: str = ""
    bars_per_day: int = 0
    days_per_year: int = 365

    def is_open(self, ts: int) -> bool:
        raise NotImplementedError

    def closed_count(self, ts: int) -> int:
        """ts 시점까지 완전히 마감된 1분봉 수 (= 진행 중이거나 다음에 열릴 봉의 인덱스)."""
        raise NotImplementedError

    def idx_to_ts(self, idx):
        """1분봉 인덱스 → 봉 시작 시각."""
        raise NotImplementedError

    def day_of_idx(self, idx):
        raise NotImplementedError

    def minute_in_day(self, idx):
        raise NotImplementedError

    def next_open_ts(self, ts: int) -> int:
        raise NotImplementedError

    # --- 타임프레임 버킷 -------------------------------------------------
    def buckets_per_day(self, tf: str) -> int:
        m = tf_minutes(tf)
        if m >= self.bars_per_day or tf == "1d":
            return 1
        return -(-self.bars_per_day // m)

    def bucket_of_idx(self, idx, tf: str):
        """1분봉 인덱스가 속한 타임프레임 버킷 번호 (연속 정수)."""
        per_day = self.buckets_per_day(tf)
        day = self.day_of_idx(idx)
        if per_day == 1:
            return day
        return day * per_day + self.minute_in_day(idx) // tf_minutes(tf)

    def bucket_range(self, bucket: int, tf: str) -> tuple[int, int]:
        """버킷 → 1분봉 인덱스 구간 [start, end)."""
        per_day = self.buckets_per_day(tf)
        if per_day == 1:
            return bucket * self.bars_per_day, (bucket + 1) * self.bars_per_day
        m = tf_minutes(tf)
        day, k = divmod(bucket, per_day)
        start = day * self.bars_per_day + k * m
        end = min(start + m, (day + 1) * self.bars_per_day)
        return start, end

    def bucket_closes_at(self, idx: int, tf: str) -> bool:
        """1분봉 idx가 마감될 때 타임프레임 봉도 함께 마감되는가."""
        return int(self.bucket_of_idx(idx + 1, tf)) != int(self.bucket_of_idx(idx, tf))

    def bar_close_ts(self, idx: int) -> int:
        return int(self.idx_to_ts(idx)) + 60


class CryptoCalendar(Calendar):
    kind = "crypto"
    bars_per_day = 1440
    days_per_year = 365

    def is_open(self, ts: int) -> bool:
        return True

    def closed_count(self, ts: int) -> int:
        return int(ts) // 60

    def idx_to_ts(self, idx):
        return np.asarray(idx, dtype=np.int64) * 60 if isinstance(idx, np.ndarray) else int(idx) * 60

    def day_of_idx(self, idx):
        return idx // 1440

    def minute_in_day(self, idx):
        return idx % 1440

    def next_open_ts(self, ts: int) -> int:
        return int(ts)


class StockCalendar(Calendar):
    """KRX 정규장: 평일 09:00~15:30 KST."""

    kind = "stock"
    bars_per_day = 390
    days_per_year = 252
    OPEN_MIN = 9 * 60  # 09:00
    # 1970-01-01(목)을 기준으로 +3일 밀면 월요일 시작 주 단위로 계산할 수 있다.
    _SHIFT = 3

    def _local(self, ts: int) -> tuple[int, int]:
        local = int(ts) + KST_OFFSET
        return local // DAY, local % DAY

    def _trading_days_before(self, day_number: int) -> tuple[int, bool]:
        """(해당 날짜 이전의 거래일 수, 해당 날짜가 거래일인지)."""
        weeks, rem = divmod(day_number + self._SHIFT, 7)
        return weeks * 5 + min(rem, 5), rem < 5

    def is_open(self, ts: int) -> bool:
        day_number, sec = self._local(ts)
        _, trading = self._trading_days_before(day_number)
        minute = sec // 60
        return trading and self.OPEN_MIN <= minute < self.OPEN_MIN + self.bars_per_day

    def closed_count(self, ts: int) -> int:
        day_number, sec = self._local(ts)
        before, trading = self._trading_days_before(day_number)
        base = before * self.bars_per_day
        if not trading:
            return base
        minute = sec // 60 - self.OPEN_MIN
        return base + max(0, min(self.bars_per_day, minute))

    def idx_to_ts(self, idx):
        tdi = idx // self.bars_per_day
        minute = idx % self.bars_per_day
        weeks = tdi // 5
        rem = tdi % 5
        day_number = weeks * 7 + rem - self._SHIFT
        out = day_number * DAY + (self.OPEN_MIN + minute) * 60 - KST_OFFSET
        return out.astype(np.int64) if isinstance(out, np.ndarray) else int(out)

    def day_of_idx(self, idx):
        return idx // self.bars_per_day

    def minute_in_day(self, idx):
        return idx % self.bars_per_day

    def next_open_ts(self, ts: int) -> int:
        if self.is_open(ts):
            return int(ts)
        return int(self.idx_to_ts(self.closed_count(ts)))


CRYPTO_CAL = CryptoCalendar()
STOCK_CAL = StockCalendar()


def calendar_for(kind: str) -> Calendar:
    if kind == "crypto":
        return CRYPTO_CAL
    if kind == "stock":
        return STOCK_CAL
    raise ValueError(f"알 수 없는 시장 종류: {kind!r}")
