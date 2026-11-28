"""전략 정의(DSL) 스키마.

전략은 코드가 아니라 선언적 JSON이다. 보조지표 목록과 진입/청산 조건 트리, 리스크 규칙으로
구성되며, 사람이든 Claude든 같은 형식으로 작성한다. 임의 코드 실행이 없어 안전하게
검증·백테스트·실거래에 그대로 쓸 수 있다.

    {
      "id": "rsi_bb_reversion", "name": "...", "market": "stock|crypto|any", "timeframe": "1d",
      "params": {"rsi_period": {"default": 14, "min": 7, "max": 28, "step": 7, "type": "int"}},
      "indicators": [{"id": "rsi", "type": "rsi", "params": {"period": "$rsi_period"}}],
      "entry": {"all": [{"left": "rsi", "op": "<", "right": 30}]},
      "exit":  {"any": [{"left": "rsi", "op": ">", "right": 70}]},
      "risk": {"stop_loss_pct": 5, "position_size_pct": 20, "max_positions": 5}
    }

매수 전용(롱 온리)이다. 신호는 봉 마감 시점에 평가하고 다음 봉 시가에 체결한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from javis.indicators import BUILTIN_FIELDS, REGISTRY
from javis.timeutil import TIMEFRAMES

ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
COMPARE_OPS = (">", ">=", "<", "<=", "==", "!=")
CROSS_OPS = ("crosses_above", "crosses_below")
TREND_OPS = ("rising", "falling")
OPS = COMPARE_OPS + CROSS_OPS + TREND_OPS

Number = Union[int, float]
NumOrParam = Union[int, float, str]


class StrategyError(ValueError):
    """전략 정의 오류. `errors`에 사람이 읽을 수 있는 문제 목록이 담긴다."""

    def __init__(self, errors: list[str] | str):
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))


class ParamSpec(BaseModel):
    """탐색 가능한 전략 파라미터. 지표 파라미터·조건 값·리스크 값에서 "$이름"으로 참조한다."""

    model_config = ConfigDict(extra="forbid")
    default: float
    min: float
    max: float
    step: float = 1.0
    type: Literal["int", "float"] = "int"
    desc: str = ""


class IndicatorSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    type: str
    params: dict[str, NumOrParam] = Field(default_factory=dict)


class RiskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position_size_pct: NumOrParam = 20.0  # 봇 자본 대비 1종목 투입 비중(%)
    max_positions: int = 5  # 동시 보유 종목 수
    stop_loss_pct: NumOrParam | None = None  # 진입가 대비 손절(%)
    take_profit_pct: NumOrParam | None = None  # 진입가 대비 익절(%)
    trailing_stop_pct: NumOrParam | None = None  # 진입 후 최고가 대비 하락 시 청산(%)
    atr_stop_mult: NumOrParam | None = None  # 진입가 - mult × ATR 손절
    atr_period: int = 14
    max_holding_bars: NumOrParam | None = None  # 최대 보유 봉 수
    cooldown_bars: int = 0  # 청산 후 재진입 대기 봉 수


class StrategySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    id: str
    name: str
    description: str = ""
    author: str = "user"  # builtin | claude | user
    market: Literal["stock", "crypto", "any"] = "any"
    timeframe: str = "1d"
    tags: list[str] = Field(default_factory=list)
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    indicators: list[IndicatorSpec] = Field(default_factory=list)
    entry: dict[str, Any]
    exit: dict[str, Any] | None = None
    risk: RiskSpec = Field(default_factory=RiskSpec)

    def default_params(self) -> dict[str, float]:
        return {name: _coerce(p, p.default) for name, p in self.params.items()}

    def resolve_params(self, overrides: dict | None = None) -> dict[str, float]:
        out = self.default_params()
        for name, value in (overrides or {}).items():
            if name not in self.params:
                raise StrategyError(f"전략에 없는 파라미터: {name}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise StrategyError(f"파라미터 '{name}' 값은 숫자여야 합니다: {value!r}")
            out[name] = _coerce(self.params[name], value)
        return out

    def to_json_dict(self) -> dict:
        data = self.model_dump(mode="json", exclude_none=True)
        for p in data["params"].values():
            for key in ("default", "min", "max", "step"):
                v = p[key]
                if isinstance(v, float) and v == int(v) and (p["type"] == "int" or key != "default"):
                    p[key] = int(v)
        return data


def _coerce(p: ParamSpec, value: float) -> float:
    return int(round(value)) if p.type == "int" else float(value)


# ---------------------------------------------------------------------------
# 조건 트리
# ---------------------------------------------------------------------------
@dataclass
class Operand:
    ref: str | None = None  # 가격 필드 또는 "지표id[.출력]"
    value: NumOrParam | None = None  # 상수 또는 "$파라미터"
    offset: int = 0  # N봉 전 값
    mul: NumOrParam = 1.0
    add: NumOrParam = 0.0


@dataclass
class Cond:
    left: Operand
    op: str
    right: Operand | None = None
    bars: NumOrParam = 1  # rising/falling: N봉 전과 비교
    for_bars: int = 1  # N봉 연속 참
    within: int = 1  # 최근 N봉 안에 참인 적 있음


@dataclass
class Group:
    kind: str  # all | any | not
    children: list["Node"] = field(default_factory=list)


Node = Union[Cond, Group]


def _is_param(value) -> bool:
    return isinstance(value, str) and value.startswith("$")


def _parse_operand(raw, path: str, errors: list[str]) -> Operand | None:
    if isinstance(raw, bool):
        errors.append(f"{path}: 불리언은 사용할 수 없습니다")
        return None
    if isinstance(raw, (int, float)):
        return Operand(value=float(raw))
    if isinstance(raw, str):
        if not raw:
            errors.append(f"{path}: 빈 참조")
            return None
        return Operand(value=raw) if raw.startswith("$") else Operand(ref=raw)
    if isinstance(raw, dict):
        extra = set(raw) - {"ref", "value", "offset", "mul", "add"}
        if extra:
            errors.append(f"{path}: 알 수 없는 키 {sorted(extra)} (가능: ref, value, offset, mul, add)")
            return None
        if ("ref" in raw) == ("value" in raw):
            errors.append(f"{path}: 'ref' 또는 'value' 중 하나만 지정해야 합니다")
            return None
        offset = raw.get("offset", 0)
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 500:
            errors.append(f"{path}.offset: 0~500 사이 정수여야 합니다")
            return None
        for key in ("mul", "add"):
            v = raw.get(key, 0)
            if isinstance(v, bool) or not (isinstance(v, (int, float)) or _is_param(v)):
                errors.append(f"{path}.{key}: 숫자 또는 \"$파라미터\"여야 합니다")
                return None
        if "ref" in raw:
            if not isinstance(raw["ref"], str) or not raw["ref"] or raw["ref"].startswith("$"):
                errors.append(f"{path}.ref: 가격 필드나 지표 id 문자열이어야 합니다")
                return None
            return Operand(ref=raw["ref"], offset=offset, mul=raw.get("mul", 1.0), add=raw.get("add", 0.0))
        v = raw["value"]
        if isinstance(v, bool) or not (isinstance(v, (int, float)) or _is_param(v)):
            errors.append(f"{path}.value: 숫자 또는 \"$파라미터\"여야 합니다")
            return None
        return Operand(value=v, mul=raw.get("mul", 1.0), add=raw.get("add", 0.0))
    errors.append(f"{path}: 숫자, 문자열 참조, 또는 객체여야 합니다")
    return None


def _positive_int(raw: dict, key: str, path: str, errors: list[str], limit: int = 500) -> int:
    v = raw.get(key, 1)
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= limit:
        errors.append(f"{path}.{key}: 1~{limit} 사이 정수여야 합니다")
        return 1
    return v


def parse_node(raw, path: str, errors: list[str], depth: int = 0) -> Node | None:
    """JSON 조건 트리를 파싱한다. 문제는 errors에 누적한다."""
    if depth > 8:
        errors.append(f"{path}: 조건 중첩이 너무 깊습니다")
        return None
    if not isinstance(raw, dict):
        errors.append(f"{path}: 조건은 객체여야 합니다")
        return None
    group_keys = [k for k in ("all", "any", "not") if k in raw]
    if group_keys:
        if len(raw) != 1:
            errors.append(f"{path}: 그룹은 all/any/not 중 하나의 키만 가져야 합니다")
            return None
        kind = group_keys[0]
        if kind == "not":
            child = parse_node(raw["not"], f"{path}.not", errors, depth + 1)
            return Group("not", [child]) if child is not None else None
        items = raw[kind]
        if not isinstance(items, list) or not items:
            errors.append(f"{path}.{kind}: 비어 있지 않은 조건 배열이어야 합니다")
            return None
        children = [parse_node(item, f"{path}.{kind}[{i}]", errors, depth + 1) for i, item in enumerate(items)]
        if any(c is None for c in children):
            return None
        return Group(kind, children)  # type: ignore[arg-type]

    extra = set(raw) - {"left", "op", "right", "bars", "for", "within"}
    if extra:
        errors.append(f"{path}: 알 수 없는 키 {sorted(extra)} (가능: left, op, right, bars, for, within)")
        return None
    op = raw.get("op")
    if op not in OPS:
        errors.append(f"{path}.op: {op!r} 는 지원하지 않습니다 (가능: {', '.join(OPS)})")
        return None
    if "left" not in raw:
        errors.append(f"{path}: 'left'가 필요합니다")
        return None
    left = _parse_operand(raw["left"], f"{path}.left", errors)
    right = None
    bars: NumOrParam = 1
    if op in TREND_OPS:
        if "right" in raw:
            errors.append(f"{path}: '{op}'에는 right를 쓰지 않습니다 (bars로 비교 구간 지정)")
            return None
        bars = raw.get("bars", 1)
        if isinstance(bars, bool) or not ((isinstance(bars, int) and 1 <= bars <= 500) or _is_param(bars)):
            errors.append(f"{path}.bars: 1~500 사이 정수 또는 \"$파라미터\"여야 합니다")
            return None
    else:
        if "right" not in raw:
            errors.append(f"{path}: 'right'가 필요합니다")
            return None
        if "bars" in raw:
            errors.append(f"{path}: 'bars'는 rising/falling에서만 씁니다")
            return None
        right = _parse_operand(raw["right"], f"{path}.right", errors)
        if right is None:
            return None
    if left is None:
        return None
    if left.ref is None and (right is None or right.ref is None):
        errors.append(f"{path}: 최소한 한쪽은 가격/지표 참조여야 합니다")
        return None
    return Cond(
        left=left, op=op, right=right, bars=bars,
        for_bars=_positive_int(raw, "for", path, errors),
        within=_positive_int(raw, "within", path, errors),
    )


def iter_conds(node: Node):
    if isinstance(node, Cond):
        yield node
    else:
        for child in node.children:
            yield from iter_conds(child)


# ---------------------------------------------------------------------------
# 검증
# ---------------------------------------------------------------------------
def _known_refs(spec: StrategySpec, upto: int | None = None) -> set[str]:
    refs = set(BUILTIN_FIELDS)
    for ind in spec.indicators[:upto]:
        meta = REGISTRY.get(ind.type)
        if meta is None:
            continue
        refs.add(ind.id)
        refs.update(f"{ind.id}.{out}" for out in meta.outputs)
    return refs


def _ref_hint(spec: StrategySpec, ref: str) -> str:
    base = ref.split(".")[0]
    for ind in spec.indicators:
        meta = REGISTRY.get(ind.type)
        if ind.id == base and meta is not None:
            return f" ('{base}'의 출력: {', '.join(meta.outputs)})"
    return ""


def parse_strategy(data: dict) -> StrategySpec:
    """dict → StrategySpec. 형식 오류는 StrategyError로 변환한다."""
    try:
        return StrategySpec.model_validate(data)
    except ValidationError as e:
        errors = []
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"])
            errors.append(f"{loc}: {err['msg']}")
        raise StrategyError(errors) from None


def check_strategy(spec: StrategySpec) -> tuple[Node, Node | None]:
    """구조 검증. 문제를 모두 모아 StrategyError로 던진다. 통과하면 (entry, exit) 트리를 돌려준다."""
    errors: list[str] = []
    if not ID_RE.match(spec.id):
        errors.append("id: 영문 소문자로 시작하는 snake_case(소문자·숫자·밑줄, 48자 이내)여야 합니다")
    if not spec.name.strip():
        errors.append("name: 비어 있습니다")
    if spec.timeframe not in TIMEFRAMES:
        errors.append(f"timeframe: {spec.timeframe!r} 는 지원하지 않습니다 (가능: {', '.join(TIMEFRAMES)})")

    for name, p in spec.params.items():
        if not ID_RE.match(name):
            errors.append(f"params.{name}: 이름은 snake_case여야 합니다")
        if not p.min <= p.default <= p.max:
            errors.append(f"params.{name}: min <= default <= max 를 만족해야 합니다")
        if p.step <= 0:
            errors.append(f"params.{name}: step은 0보다 커야 합니다")

    def check_param(value, path: str) -> None:
        if _is_param(value) and value[1:] not in spec.params:
            errors.append(f"{path}: 정의되지 않은 파라미터 {value} (params에 추가 필요)")

    seen: set[str] = set()
    for i, ind in enumerate(spec.indicators):
        path = f"indicators[{i}]"
        if not ID_RE.match(ind.id):
            errors.append(f"{path}.id: {ind.id!r} 는 snake_case여야 합니다")
        if ind.id in BUILTIN_FIELDS:
            errors.append(f"{path}.id: {ind.id!r} 는 예약된 가격 필드 이름입니다")
        if ind.id in seen:
            errors.append(f"{path}.id: {ind.id!r} 중복")
        seen.add(ind.id)
        meta = REGISTRY.get(ind.type)
        if meta is None:
            errors.append(f"{path}.type: 알 수 없는 지표 {ind.type!r} (가능: {', '.join(REGISTRY)})")
            continue
        known = {p.name: p for p in meta.params}
        for key, value in ind.params.items():
            if key not in known:
                errors.append(f"{path}.params: '{ind.type}'에 없는 파라미터 '{key}' (가능: {', '.join(known) or '없음'})")
                continue
            if known[key].kind == "source":
                if not isinstance(value, str) or value not in _known_refs(spec, i):
                    errors.append(
                        f"{path}.params.{key}: {value!r} 는 가격 필드나 앞서 정의한 지표여야 합니다"
                        + _ref_hint(spec, str(value))
                    )
            elif isinstance(value, str):
                if not _is_param(value):
                    errors.append(f"{path}.params.{key}: 숫자 또는 \"$파라미터\"여야 합니다")
                check_param(value, f"{path}.params.{key}")

    refs = _known_refs(spec)

    def check_operand(o: Operand | None, path: str) -> None:
        if o is None:
            return
        if o.ref is not None and o.ref not in refs:
            errors.append(f"{path}: 알 수 없는 참조 {o.ref!r}{_ref_hint(spec, o.ref)}")
        check_param(o.value, path)
        check_param(o.mul, f"{path}.mul")
        check_param(o.add, f"{path}.add")

    entry = parse_node(spec.entry, "entry", errors)
    exit_ = parse_node(spec.exit, "exit", errors) if spec.exit is not None else None
    for label, tree in (("entry", entry), ("exit", exit_)):
        if tree is None:
            continue
        for cond in iter_conds(tree):
            check_operand(cond.left, f"{label}.left")
            check_operand(cond.right, f"{label}.right")
            check_param(cond.bars, f"{label}.bars")

    r = spec.risk
    for key in ("position_size_pct", "stop_loss_pct", "take_profit_pct", "trailing_stop_pct",
                "atr_stop_mult", "max_holding_bars"):
        value = getattr(r, key)
        if isinstance(value, str):
            if not _is_param(value):
                errors.append(f"risk.{key}: 숫자 또는 \"$파라미터\"여야 합니다")
            check_param(value, f"risk.{key}")
        elif value is not None and value <= 0:
            errors.append(f"risk.{key}: 0보다 커야 합니다")
    if isinstance(r.position_size_pct, (int, float)) and r.position_size_pct > 100:
        errors.append("risk.position_size_pct: 100 이하여야 합니다")
    if not 1 <= r.max_positions <= 50:
        errors.append("risk.max_positions: 1~50 사이여야 합니다")
    if not 1 <= r.atr_period <= 200:
        errors.append("risk.atr_period: 1~200 사이여야 합니다")
    if r.cooldown_bars < 0:
        errors.append("risk.cooldown_bars: 0 이상이어야 합니다")
    has_exit = spec.exit is not None or any(
        getattr(r, k) is not None
        for k in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "atr_stop_mult", "max_holding_bars")
    )
    if not has_exit:
        errors.append("청산 방법이 없습니다: exit 조건 또는 risk의 손절/익절/추적손절/최대 보유 봉 중 하나는 필요합니다")

    if errors:
        raise StrategyError(errors)
    assert entry is not None
    return entry, exit_
