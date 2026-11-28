"""전역 리스크 관리: 비상 정지(킬 스위치), 일일 손실 한도, 1회 주문 금액 한도."""

from __future__ import annotations

DEFAULT_RISK = {
    "daily_loss_limit_pct": 5.0,  # 당일 손실이 시작 평가금액의 N%를 넘으면 신규 진입 중단 (0이면 사용 안 함)
    "max_order_krw": 5_000_000.0,  # 1회 주문 금액 상한 (0이면 제한 없음)
}
_SETTINGS_KEY = "risk.settings"
_STATE_KEY = "risk.state"


class RiskManager:
    def __init__(self, db):
        self.db = db
        self.settings = dict(DEFAULT_RISK)
        self.settings.update(db.kv_get(_SETTINGS_KEY, {}) or {})
        state = db.kv_get(_STATE_KEY, {}) or {}
        self.halted: bool = bool(state.get("halted", False))
        self.halt_reason: str = state.get("reason", "")
        self.halt_kind: str = state.get("kind", "")
        self.halt_day: int | None = state.get("day")

    def update_settings(self, values: dict) -> dict:
        for key in DEFAULT_RISK:
            if key in values and values[key] is not None:
                v = float(values[key])
                if v < 0:
                    raise ValueError(f"{key}는 0 이상이어야 합니다")
                self.settings[key] = v
        self.db.kv_set(_SETTINGS_KEY, self.settings)
        return self.settings

    def _save(self) -> None:
        self.db.kv_set(
            _STATE_KEY,
            {"halted": self.halted, "reason": self.halt_reason, "kind": self.halt_kind, "day": self.halt_day},
        )

    def halt(self, kind: str, reason: str, day: int | None = None) -> None:
        self.halted, self.halt_kind, self.halt_reason, self.halt_day = True, kind, reason, day
        self._save()

    def resume(self) -> None:
        self.halted, self.halt_kind, self.halt_reason, self.halt_day = False, "", "", None
        self._save()

    def reload(self) -> None:
        self.__init__(self.db)

    def on_new_day(self, day: int) -> bool:
        """날짜가 바뀌면 일일 손실 한도로 걸린 정지를 자동 해제한다. 해제했으면 True."""
        if self.halted and self.halt_kind == "daily_loss" and self.halt_day != day:
            self.resume()
            return True
        return False

    def check_daily_loss(self, equity: float, day_start_equity: float, day: int) -> bool:
        """한도 초과 시 신규 진입을 정지시키고 True를 돌려준다."""
        limit = self.settings.get("daily_loss_limit_pct", 0.0)
        if self.halted or limit <= 0 or day_start_equity <= 0:
            return False
        loss_pct = (1.0 - equity / day_start_equity) * 100.0
        if loss_pct >= limit:
            self.halt("daily_loss", f"일일 손실 한도 도달 (-{loss_pct:.2f}% ≥ {limit:g}%)", day)
            return True
        return False

    def cap_order(self, amount: float) -> float:
        cap = self.settings.get("max_order_krw", 0.0)
        return min(amount, cap) if cap > 0 else amount

    def state(self) -> dict:
        return {"halted": self.halted, "reason": self.halt_reason, "kind": self.halt_kind, "settings": self.settings}
