"""시계. 가상 모드에서는 배속을 조절할 수 있다.

1배속이면 실제 시각과 같이 흐르고, 배속을 올리면 가상 시각이 그만큼 빨리 흐른다
(예: 60배속 = 실제 1초에 가상 1분). 가상 시세가 시각의 함수이므로 배속을 올려도
시세·체결 로직은 동일하다. 실제 API 연결 시에는 항상 1배속(실시간)으로 쓴다.
"""

from __future__ import annotations

import threading
import time

SPEEDS = (1, 10, 60, 300, 1200)
_KEY = "clock.state"


class SimClock:
    def __init__(self, db=None):
        self._db = db
        self._lock = threading.Lock()
        state = db.kv_get(_KEY) if db is not None else None
        wall = time.time()
        if state:
            self._speed = float(state.get("speed", 1.0))
            sim = float(state.get("sim", wall))
            if self._speed == 1.0:
                # 실시간 모드: 꺼져 있던 시간만큼 가상 시각도 흐른 것으로 본다
                sim += max(wall - float(state.get("wall", wall)), 0.0)
        else:
            self._speed = 1.0
            sim = wall
        self._anchor_sim = sim
        self._anchor_wall = wall

    def now(self) -> int:
        with self._lock:
            return int(self._anchor_sim + (time.time() - self._anchor_wall) * self._speed)

    @property
    def speed(self) -> float:
        return self._speed

    def offset(self) -> float:
        """가상 시각이 실제 시각보다 얼마나 앞서 있는지(초)."""
        return self.now() - time.time()

    def _rebase_locked(self, sim: float) -> None:
        self._anchor_sim = float(sim)
        self._anchor_wall = time.time()

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError("배속은 0보다 커야 합니다")
        with self._lock:
            sim = self._anchor_sim + (time.time() - self._anchor_wall) * self._speed
            self._rebase_locked(sim)
            self._speed = float(speed)
        self.save()

    def rebase(self, sim_ts: float) -> None:
        """현재 가상 시각을 sim_ts로 맞춘다 (엔진이 처리 속도를 못 따라갈 때 사용)."""
        with self._lock:
            self._rebase_locked(sim_ts)

    def reset(self) -> None:
        """실제 시각·1배속으로 되돌린다."""
        with self._lock:
            self._speed = 1.0
            self._rebase_locked(time.time())
        self.save()

    def save(self) -> None:
        if self._db is not None:
            self._db.kv_set(_KEY, {"sim": self.now(), "speed": self._speed, "wall": time.time()})


class ManualClock:
    """테스트용 수동 시계."""

    speed = 1.0

    def __init__(self, ts: int):
        self._ts = int(ts)

    def now(self) -> int:
        return self._ts

    def set(self, ts: int) -> None:
        self._ts = int(ts)

    def advance(self, seconds: int) -> None:
        self._ts += int(seconds)

    def offset(self) -> float:
        return 0.0

    def set_speed(self, speed: float) -> None:
        self.speed = float(speed)

    def rebase(self, sim_ts: float) -> None:
        self._ts = int(sim_ts)

    def reset(self) -> None:
        pass

    def save(self) -> None:
        pass
