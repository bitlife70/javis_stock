"""전략 조건을 사람이 읽을 수 있는 한국어 문장으로 풀어 쓴다."""

from __future__ import annotations

from javis.indicators import REGISTRY
from javis.strategy.schema import Cond, Node, Operand, StrategyError, StrategySpec, check_strategy

_FIELD_LABELS = {
    "open": "시가", "high": "고가", "low": "저가", "close": "종가", "volume": "거래량",
    "hl2": "(고가+저가)/2", "hlc3": "(고가+저가+종가)/3", "ohlc4": "(시+고+저+종)/4",
    "bar_in_day": "당일 봉 순번",
}
_OUTPUT_LABELS = {
    "signal": "시그널", "hist": "히스토그램", "upper": "상단", "lower": "하단", "middle": "중심선",
    "pctb": "%B", "bandwidth": "밴드폭", "plus_di": "+DI", "minus_di": "-DI", "k": "%K", "d": "%D",
    "tenkan": "전환선", "kijun": "기준선", "span_a": "선행스팬A", "span_b": "선행스팬B",
    "cloud_top": "구름 상단", "cloud_bottom": "구름 하단", "direction": "방향", "line": "선",
    "target": "목표가", "range": "변동폭", "day_open": "당일 시가", "up": "Up", "down": "Down", "osc": "오실레이터",
}
_SHORT = {
    "sma": "SMA", "ema": "EMA", "wma": "WMA", "hma": "HMA", "vwma": "VWMA", "macd": "MACD", "adx": "ADX",
    "supertrend": "슈퍼트렌드", "psar": "PSAR", "ichimoku": "일목", "aroon": "아룬", "rsi": "RSI",
    "stoch": "스토캐스틱", "stochrsi": "StochRSI", "cci": "CCI", "willr": "%R", "roc": "ROC", "mom": "모멘텀",
    "mfi": "MFI", "disparity": "이격도", "zscore": "Z", "bbands": "볼린저", "atr": "ATR", "natr": "ATR%",
    "keltner": "켈트너", "donchian": "돈키언", "envelope": "엔벨로프", "stddev": "표준편차", "obv": "OBV",
    "vma": "거래량MA", "volume_ratio": "거래량비율", "cmf": "CMF", "vwap": "VWAP", "highest": "최고",
    "lowest": "최저", "prevday": "전일", "vbreak": "변동성돌파",
}


def _fmt_num(v) -> str:
    if isinstance(v, str):
        return v
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:g}"


def indicator_label(spec: StrategySpec, ind_id: str, params: dict | None = None) -> str:
    """지표 표시 이름. 예: RSI(14), MACD(12,26,9)"""
    params = params or {}
    for ind in spec.indicators:
        if ind.id != ind_id:
            continue
        meta = REGISTRY.get(ind.type)
        if meta is None:
            return ind_id
        parts = []
        for p in meta.params:
            value = ind.params.get(p.name, p.default)
            if isinstance(value, str) and value.startswith("$"):
                value = params.get(value[1:], value)
            if p.kind == "source":
                if value != p.default:
                    parts.append(ref_label(spec, str(value), params) if str(value) != ind_id else str(value))
                continue
            parts.append(_fmt_num(value))
        name = _SHORT.get(ind.type, ind.type.upper())
        return f"{name}({','.join(parts)})" if parts else name
    return ind_id


def ref_label(spec: StrategySpec, ref: str, params: dict | None = None) -> str:
    if ref in _FIELD_LABELS:
        return _FIELD_LABELS[ref]
    base, _, out = ref.partition(".")
    label = indicator_label(spec, base, params)
    if not out:
        return label
    ind = next((i for i in spec.indicators if i.id == base), None)
    meta = REGISTRY.get(ind.type) if ind else None
    if meta and (len(meta.outputs) == 1 or out == ind.type):
        return label
    return f"{label} {_OUTPUT_LABELS.get(out, out)}"


def _operand(spec: StrategySpec, o: Operand, params: dict) -> str:
    def val(v):
        if isinstance(v, str) and v.startswith("$"):
            return _fmt_num(params[v[1:]]) if v[1:] in params else v
        return _fmt_num(v)

    if o.ref is not None:
        text = ref_label(spec, o.ref, params)
        if o.offset:
            text = f"{o.offset}봉 전 {text}"
    else:
        text = val(o.value)
    if o.mul != 1.0:
        text = f"{text}×{val(o.mul)}"
    if o.add != 0.0:
        add = val(o.add)
        text = f"{text}{'' if str(add).startswith('-') else '+'}{add}"
    return text


def _cond(spec: StrategySpec, c: Cond, params: dict) -> str:
    left = _operand(spec, c.left, params)
    if c.op in ("rising", "falling"):
        bars = c.bars
        if isinstance(bars, str) and bars[1:] in params:
            bars = int(params[bars[1:]])
        word = "상승" if c.op == "rising" else "하락"
        text = f"{left} {bars}봉 전보다 {word}"
    else:
        right = _operand(spec, c.right, params)  # type: ignore[arg-type]
        if c.op == "crosses_above":
            text = f"{left} ↗ {right} 상향 돌파"
        elif c.op == "crosses_below":
            text = f"{left} ↘ {right} 하향 돌파"
        else:
            sym = {">=": "≥", "<=": "≤", "==": "=", "!=": "≠"}.get(c.op, c.op)
            text = f"{left} {sym} {right}"
    if c.for_bars > 1:
        text += f" ({c.for_bars}봉 연속)"
    if c.within > 1:
        text += f" (최근 {c.within}봉 이내)"
    return text


def describe_node(spec: StrategySpec, node: Node, params: dict | None = None) -> dict:
    """조건 트리를 UI용 구조로 변환: {"kind": "all|any|not|cond", "text": ..., "children": [...]}"""
    params = params if params is not None else spec.default_params()
    if isinstance(node, Cond):
        return {"kind": "cond", "text": _cond(spec, node, params)}
    return {"kind": node.kind, "children": [describe_node(spec, c, params) for c in node.children]}


def node_text(desc: dict) -> str:
    if desc["kind"] == "cond":
        return desc["text"]
    parts = [node_text(c) for c in desc["children"]]
    if desc["kind"] == "not":
        return f"아님({parts[0]})"
    joiner = " 그리고 " if desc["kind"] == "all" else " 또는 "
    wrapped = [f"({p})" if c["kind"] in ("all", "any") and len(c["children"]) > 1 else p
               for p, c in zip(parts, desc["children"])]
    return joiner.join(wrapped)


def risk_lines(spec: StrategySpec, params: dict | None = None) -> list[str]:
    params = params if params is not None else spec.default_params()
    r = spec.risk

    def val(v):
        if isinstance(v, str) and v.startswith("$"):
            return _fmt_num(params.get(v[1:], v))
        return _fmt_num(v)

    lines = [f"종목당 자본의 {val(r.position_size_pct)}% 투입, 최대 {r.max_positions}종목"]
    if r.stop_loss_pct is not None:
        lines.append(f"손절 -{val(r.stop_loss_pct)}%")
    if r.atr_stop_mult is not None:
        lines.append(f"ATR({r.atr_period})×{val(r.atr_stop_mult)} 손절")
    if r.take_profit_pct is not None:
        lines.append(f"익절 +{val(r.take_profit_pct)}%")
    if r.trailing_stop_pct is not None:
        lines.append(f"추적 손절 {val(r.trailing_stop_pct)}% (고점 대비)")
    if r.max_holding_bars is not None:
        lines.append(f"최대 {val(r.max_holding_bars)}봉 보유")
    if r.cooldown_bars:
        lines.append(f"청산 후 {r.cooldown_bars}봉 재진입 대기")
    return lines


def describe_strategy(spec: StrategySpec, params: dict | None = None) -> dict:
    """전략 요약(조건 설명 포함). 구조가 잘못된 전략이면 error 필드를 채운다."""
    try:
        entry, exit_ = check_strategy(spec)
        resolved = spec.resolve_params(params)
    except StrategyError as e:
        return {"error": e.errors}
    entry_desc = describe_node(spec, entry, resolved)
    exit_desc = describe_node(spec, exit_, resolved) if exit_ is not None else None
    return {
        "entry": entry_desc,
        "exit": exit_desc,
        "entry_text": node_text(entry_desc),
        "exit_text": node_text(exit_desc) if exit_desc else "",
        "risk": risk_lines(spec, resolved),
        "indicators": [
            {"id": ind.id, "type": ind.type, "label": indicator_label(spec, ind.id, resolved),
             "overlay": REGISTRY[ind.type].overlay, "outputs": list(REGISTRY[ind.type].outputs)}
            for ind in spec.indicators
        ],
    }
