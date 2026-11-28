"""전략 DSL: 검증, 조건 평가, 기본 제공 전략."""

import numpy as np
import pandas as pd
import pytest

from javis.strategy.compiler import compile_strategy, validate_strategy
from javis.strategy.describe import describe_strategy
from javis.strategy.schema import StrategyError, parse_strategy


def frame(close, **extra):
    close = np.asarray(close, dtype=float)
    n = len(close)
    data = {
        "ts": np.arange(n) * 60, "open": close, "high": close + 1, "low": close - 1, "close": close,
        "volume": np.full(n, 10.0), "day": np.zeros(n, dtype=int), "bar_in_day": np.arange(n),
    }
    data.update(extra)
    return pd.DataFrame(data)


def spec_of(entry, exit_=None, indicators=None, risk=None, params=None):
    data = {
        "id": "t", "name": "t", "indicators": indicators or [], "entry": entry,
        "risk": risk or {"stop_loss_pct": 5}, "params": params or {},
    }
    if exit_ is not None:
        data["exit"] = exit_
    return parse_strategy(data)


def test_builtin_strategies_are_valid(store):
    specs, invalid = store.load_all()
    assert invalid == []
    assert len(specs) >= 10
    for _source, spec in specs.values():
        d = describe_strategy(spec)
        assert "error" not in d and d["entry_text"]


def test_comparisons_and_crosses():
    close = [1, 2, 3, 2, 1, 2, 3, 4]
    df = frame(close)
    ind = [{"id": "m", "type": "sma", "params": {"period": 2}}]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": "crosses_above", "right": 2.5}]}), df)
    assert c.entry.tolist() == [False, False, True, False, False, False, True, False]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": "crosses_below", "right": 2.5}]}), df)
    assert c.entry.tolist() == [False, False, False, True, False, False, False, False]
    # NaN 구간(이동평균 준비 전)은 항상 거짓
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": ">=", "right": "m"}]}, indicators=ind), df)
    assert c.entry.tolist() == [False, True, True, False, False, True, True, True]
    c = compile_strategy(spec_of({"not": {"left": "close", "op": ">", "right": 2}}), df)
    assert c.entry.tolist() == [True, True, False, True, True, True, False, False]


def test_offset_mul_within_for_rising():
    close = [10, 11, 12, 11, 12, 13, 14, 13]
    df = frame(close)
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": ">", "right": {"ref": "close", "offset": 1}}]}), df)
    assert c.entry.tolist() == [False, True, True, False, True, True, True, False]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": ">", "right": {"ref": "close", "offset": 1}, "for": 3}]}), df)
    assert c.entry.tolist() == [False, False, False, False, False, False, True, False]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": "<", "right": {"ref": "close", "offset": 1}, "within": 2}]}), df)
    assert c.entry.tolist() == [False, False, False, True, True, False, False, True]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": "rising", "bars": 2}]}), df)
    assert c.entry.tolist() == [False, False, True, False, False, True, True, False]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": ">", "right": {"ref": "close", "offset": 1, "mul": 1.05}}]}), df)
    # 직전 종가보다 5% 넘게 오른 봉만: 10→11(+10%), 11→12(+9.1%), 11→12, 12→13(+8.3%), 13→14(+7.7%)
    assert c.entry.tolist() == [False, True, True, False, True, True, True, False]
    c = compile_strategy(spec_of({"all": [{"left": "close", "op": ">", "right": {"ref": "close", "offset": 1, "mul": 1.09}}]}), df)
    assert c.entry.tolist() == [False, True, True, False, True, False, False, False]


def test_params_and_groups():
    df = frame([1, 5, 9, 5, 1, 5, 9])
    spec = spec_of(
        {"any": [{"all": [{"left": "close", "op": ">", "right": "$lo"}, {"left": "close", "op": "<", "right": "$hi"}]},
                 {"left": "close", "op": "==", "right": 1}]},
        params={"lo": {"default": 4, "min": 0, "max": 10}, "hi": {"default": 6, "min": 0, "max": 10}},
    )
    assert compile_strategy(spec, df).entry.tolist() == [True, True, False, True, True, True, False]
    assert compile_strategy(spec, df, {"hi": 10}).entry.tolist() == [True, True, True, True, True, True, True]
    with pytest.raises(StrategyError):
        compile_strategy(spec, df, {"nope": 1})


def test_indicator_source_chain():
    spec = spec_of(
        {"all": [{"left": "rsi_ma", "op": ">", "right": 50}]},
        indicators=[{"id": "rsi", "type": "rsi", "params": {"period": 5}},
                    {"id": "rsi_ma", "type": "sma", "params": {"period": 3, "source": "rsi"}}],
    )
    validate_strategy(spec)
    c = compile_strategy(spec, frame(np.arange(1, 40, dtype=float)))
    assert c.entry[-1] and not c.entry[0]


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (lambda d: d.update(id="Bad Id"), "snake_case"),
        (lambda d: d.update(timeframe="2h"), "timeframe"),
        (lambda d: d["indicators"].append({"id": "x", "type": "nope"}), "알 수 없는 지표"),
        (lambda d: d["indicators"].append({"id": "close", "type": "sma"}), "예약"),
        (lambda d: d["indicators"].append({"id": "r", "type": "rsi", "params": {"length": 3}}), "없는 파라미터"),
        (lambda d: d["indicators"].append({"id": "r", "type": "rsi", "params": {"period": "$missing"}}), "정의되지 않은 파라미터"),
        (lambda d: d["indicators"].append({"id": "r", "type": "rsi", "params": {"period": 0}}), "최소값"),
        (lambda d: d.update(entry={"all": [{"left": "ghost", "op": ">", "right": 1}]}), "알 수 없는 참조"),
        (lambda d: d.update(entry={"all": [{"left": "close", "op": "=>", "right": 1}]}), "지원하지 않습니다"),
        (lambda d: d.update(entry={"all": []}), "비어 있지 않은"),
        (lambda d: d.update(entry={"all": [{"left": 1, "op": ">", "right": 2}]}), "한쪽은"),
        (lambda d: d.update(risk={}), "청산 방법"),
        (lambda d: d.update(risk={"stop_loss_pct": -1}), "0보다"),
        (lambda d: d.update(risk={"stop_loss_pct": 5, "position_size_pct": 150}), "100 이하"),
        (lambda d: d.update(extra_field=1), "extra_field"),
    ],
)
def test_validation_errors(mutate, needle):
    data = {"id": "ok", "name": "ok", "indicators": [], "entry": {"all": [{"left": "close", "op": ">", "right": 1}]},
            "risk": {"stop_loss_pct": 5}}
    mutate(data)
    with pytest.raises(StrategyError) as e:
        validate_strategy(parse_strategy(data))
    assert any(needle in msg for msg in e.value.errors), e.value.errors


def test_store_save_and_delete(tmp_path, store):
    from javis.strategy.store import StrategyStore

    s = StrategyStore(tmp_path)
    spec = store.get("golden_cross")[1].model_copy(update={"id": "mine", "author": "user"})
    s.save(spec)
    assert s.get("mine")[0] == "user" and s.exists("mine")
    assert s.unique_id("mine") == "mine_2"
    with pytest.raises(StrategyError):
        s.save(spec, overwrite=False)
    s.delete("mine")
    assert not s.exists("mine")
    (tmp_path / "user" / "broken.json").write_text("{not json", encoding="utf-8")
    specs, invalid = s.load_all()
    assert specs == {} and invalid[0]["file"] == "user/broken.json"
