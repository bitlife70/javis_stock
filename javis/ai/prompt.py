"""Claude에게 보내는 전략 작성 지침. 지표 목록은 레지스트리에서 자동 생성한다."""

from __future__ import annotations

import json

from javis.indicators import REGISTRY
from javis.strategy.schema import OPS
from javis.timeutil import TIMEFRAMES

SYSTEM_PROMPT = (
    "You design rule-based technical analysis trading strategies. "
    "Reply with exactly one JSON object and nothing else."
)

_EXAMPLE_1 = {
    "id": "macd_adx_trend",
    "name": "MACD + ADX 추세 확인",
    "description": "MACD가 시그널선을 상향 돌파하고 ADX로 추세 강도가 확인되며 가격이 중기 EMA 위에 있을 때 매수. MACD 데드크로스에 청산.",
    "market": "any",
    "timeframe": "1d",
    "tags": ["추세", "MACD", "ADX"],
    "params": {
        "adx_min": {"default": 20, "min": 15, "max": 30, "step": 5, "type": "int", "desc": "최소 ADX"},
        "trail": {"default": 10, "min": 6, "max": 14, "step": 2, "type": "float", "desc": "추적 손절(%)"},
    },
    "indicators": [
        {"id": "macd", "type": "macd", "params": {"fast": 12, "slow": 26, "signal": 9}},
        {"id": "adx", "type": "adx", "params": {"period": 14}},
        {"id": "ema_trend", "type": "ema", "params": {"period": 60}},
    ],
    "entry": {"all": [
        {"left": "macd.macd", "op": "crosses_above", "right": "macd.signal", "within": 3},
        {"left": "adx.adx", "op": ">", "right": "$adx_min"},
        {"left": "close", "op": ">", "right": "ema_trend"},
    ]},
    "exit": {"any": [{"left": "macd.macd", "op": "crosses_below", "right": "macd.signal"}]},
    "risk": {"position_size_pct": 20, "max_positions": 5, "trailing_stop_pct": "$trail"},
}

_EXAMPLE_2 = {
    "id": "donchian_volume_breakout",
    "name": "거래량 동반 채널 돌파",
    "description": "직전 20봉 최고가를 종가가 넘고 거래량이 평소의 1.5배 이상일 때 매수. 직전 10봉 최저가 이탈 시 청산, ATR 2배 손절.",
    "market": "any",
    "timeframe": "1d",
    "tags": ["돌파", "거래량"],
    "params": {
        "entry_n": {"default": 20, "min": 10, "max": 40, "step": 10, "type": "int", "desc": "돌파 기준 기간"},
        "vol_mult": {"default": 1.5, "min": 1.0, "max": 2.5, "step": 0.5, "type": "float", "desc": "거래량 배수"},
    },
    "indicators": [
        {"id": "dc_in", "type": "donchian", "params": {"period": "$entry_n"}},
        {"id": "dc_out", "type": "donchian", "params": {"period": 10}},
        {"id": "vr", "type": "volume_ratio", "params": {"period": 20}},
    ],
    "entry": {"all": [
        {"left": "close", "op": ">", "right": {"ref": "dc_in.upper", "offset": 1}},
        {"left": "vr", "op": ">", "right": "$vol_mult"},
    ]},
    "exit": {"any": [{"left": "close", "op": "<", "right": {"ref": "dc_out.lower", "offset": 1}}]},
    "risk": {"position_size_pct": 20, "max_positions": 5, "atr_stop_mult": 2.0, "atr_period": 14},
}


def indicator_table() -> str:
    lines = ["| type | 이름 | params (기본값) | outputs (첫 번째가 기본 출력) | 비고 |", "|---|---|---|---|---|"]
    for ind in REGISTRY.values():
        params = ", ".join(f"{p.name}={p.default}" for p in ind.params) or "-"
        lines.append(f"| {ind.key} | {ind.label} | {params} | {', '.join(ind.outputs)} | {ind.desc} |")
    return "\n".join(lines)


def strategy_guide() -> str:
    """전략 DSL 설명서. Claude 프롬프트와 CLAUDE.md 양쪽에서 쓴다."""
    return f"""## 시스템이 전략을 실행하는 방식
- 매수 전용(롱 온리)이다. 공매도·레버리지는 없다.
- 봉이 마감될 때 entry/exit 조건을 평가하고, 참이면 **다음 봉 시가**에 시장가로 체결한다.
- 미보유 종목은 entry만, 보유 종목은 exit만 본다. 손절·익절·추적손절은 risk에 적으면 봉 중 가격으로 감시한다.
- 입력은 가격(OHLCV)과 아래 보조지표뿐이다. 뉴스·재무·호가 데이터는 없다.
- 거래 비용: 주식은 수수료 약 0.015% + 매도 시 세금 약 0.20%, 가상자산은 수수료 0.05%, 시장가 슬리피지 약 0.05%.
  매매가 잦은 전략은 비용에 잠식되므로 신호 빈도를 고려한다.

## 전략 JSON 형식
```
{{
  "id": "snake_case_영문_id",            // 소문자·숫자·밑줄, 48자 이내
  "name": "한글 전략 이름",
  "description": "어떤 상황에서 왜 사고 파는지 2~3문장",
  "market": "stock" | "crypto" | "any",   // stock=KOSPI/KOSDAQ, crypto=업비트 원화마켓
  "timeframe": "{' | '.join(TIMEFRAMES)}",
  "tags": ["추세", "돌파", ...],
  "params": {{                              // 탐색(최적화)할 값. 다른 곳에서 "$이름"으로 참조
    "이름": {{"default": 14, "min": 7, "max": 28, "step": 7, "type": "int" | "float", "desc": "설명"}}
  }},
  "indicators": [                           // 사용할 지표. id는 조건에서 참조할 별칭
    {{"id": "rsi", "type": "rsi", "params": {{"period": "$이름"}}}}
  ],
  "entry": <조건>,                          // 필수
  "exit": <조건>,                           // 선택(없으면 risk의 청산 규칙만 사용)
  "risk": {{
    "position_size_pct": 20,                // 봇 자본 대비 종목당 투입 비중(%)
    "max_positions": 5,                     // 동시 보유 종목 수
    "stop_loss_pct": 5,                     // 진입가 대비 손절(%)        (선택)
    "take_profit_pct": 10,                  // 진입가 대비 익절(%)        (선택)
    "trailing_stop_pct": 8,                 // 진입 후 고점 대비 하락(%)  (선택)
    "atr_stop_mult": 2.0, "atr_period": 14, // 진입가 - mult×ATR 손절    (선택)
    "max_holding_bars": 20,                 // 최대 보유 봉 수            (선택)
    "cooldown_bars": 0                      // 청산 후 재진입 대기 봉 수
  }}
}}
```
risk의 숫자 값과 지표 params의 숫자 값에는 "$파라미터"를 쓸 수 있다.

## 조건 문법
- 그룹: `{{"all": [조건, ...]}}` (모두 참), `{{"any": [조건, ...]}}` (하나라도 참), `{{"not": 조건}}`. 중첩 가능.
- 비교: `{{"left": 피연산자, "op": 연산자, "right": 피연산자}}`
- 연산자: {', '.join(OPS)}
  - crosses_above / crosses_below: 이번 봉에서 left가 right를 상향/하향 돌파
  - rising / falling: right 없이 `"bars": N` — left가 N봉 전보다 높다/낮다
- 조건 옵션: `"within": N` (최근 N봉 안에 참인 적 있음), `"for": N` (N봉 연속 참)
- 피연산자:
  - 숫자: `30`
  - 파라미터: `"$oversold"`
  - 가격 필드: "open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4"
  - 지표: `"지표id"`(기본 출력) 또는 `"지표id.출력이름"` (예: "macd.signal", "bb.upper")
  - 객체: `{{"ref": "지표id.출력", "offset": 1, "mul": 1.02, "add": 0}}` — offset은 N봉 전 값, mul/add는 배수·가감
  - "bar_in_day": 당일 몇 번째 봉인지(0부터). 분봉 전략에서 `bar_in_day == 0`은 새 거래일의 첫 봉
- 지표의 source 파라미터에는 가격 필드나 **앞서 정의한** 지표 id(예: "bb.bandwidth")를 넣을 수 있다.

## 사용 가능한 보조지표 (이 목록에 있는 type만 쓸 수 있다)
{indicator_table()}

## 작성 지침
- 역할이 다른 지표를 2~4개 조합한다(예: 추세 필터 + 진입 타이밍 + 거래량 확인). 같은 정보를 중복해서 보는 조건은 피한다.
- 조건이 너무 많거나 엄격하면 신호가 거의 나오지 않는다. entry 조건은 보통 2~5개가 적당하다.
- 조정해 볼 만한 값은 params로 빼고 탐색 범위(min/max/step)를 현실적으로 잡는다. 파라미터는 2~4개가 적당하다.
- 반드시 청산 방법을 둔다(exit 조건 또는 risk의 청산 규칙). 손절을 포함하는 것을 권장한다.
- 돌파 판정은 현재 봉이 포함된 채널과 비교하지 말고 offset 1(직전 봉 기준 채널)과 비교한다.
- 일봉(1d) 전략과 분봉 전략은 값의 스케일이 다르다. 타임프레임에 맞는 기간·손절 폭을 쓴다.
- OBV처럼 누적형 지표는 절대값이 아니라 이동평균과의 비교나 rising/falling으로 쓴다.

## 예시
```json
{json.dumps(_EXAMPLE_1, ensure_ascii=False, indent=1)}
```
```json
{json.dumps(_EXAMPLE_2, ensure_ascii=False, indent=1)}
```"""


def build_prompt(
    request: str,
    market: str = "any",
    timeframe: str | None = None,
    count: int = 1,
    existing_ids: list[str] | None = None,
    base: dict | None = None,
    feedback: dict | None = None,
) -> str:
    market_text = {"stock": "국내 주식(KOSPI/KOSDAQ)", "crypto": "가상자산(업비트 원화마켓)"}.get(market, "주식·가상자산 공용")
    parts = [
        "기술적 분석 기반 자동매매 시스템에서 쓸 매매 전략을 설계해 주세요. 아래 설명서의 전략 JSON 형식을 정확히 따라야 합니다.",
        strategy_guide(),
        "## 이번 요청",
        f"- 요청 내용: {request.strip()}",
        f"- 대상 시장: {market_text} → market 값은 \"{market}\"",
        f"- 타임프레임: {timeframe}" if timeframe else "- 타임프레임: 요청에 맞게 직접 선택",
        f"- 만들 전략 수: {count}개" + (" (서로 접근 방식이 뚜렷이 다른 전략으로)" if count > 1 else ""),
    ]
    if existing_ids:
        parts.append(f"- 이미 있는 전략 id(겹치지 않게): {', '.join(existing_ids)}")
    if base is not None:
        parts += ["", "## 개선할 기존 전략", "```json", json.dumps(base, ensure_ascii=False, indent=1), "```"]
        if feedback:
            parts += [
                "이 전략의 백테스트 결과(합성 시세 기준)는 다음과 같습니다. 약점을 보완하는 방향으로 고치되 새 id를 쓰세요.",
                "```json", json.dumps(feedback, ensure_ascii=False), "```",
            ]
    parts += [
        "",
        "## 출력 형식",
        "설명 문장이나 코드 블록 표시 없이 아래 형태의 JSON 객체 하나만 출력하세요.",
        '{"strategies": [ <전략 JSON>, ... ], "notes": "설계 의도와 주의점을 2~4문장으로 요약"}',
    ]
    return "\n".join(parts)


def build_repair_prompt(original_prompt: str, failures: list[dict]) -> str:
    parts = [
        original_prompt,
        "",
        "## 수정 요청",
        "앞서 아래 전략들을 받았지만 검증에서 오류가 났습니다. 오류를 고친 전략만 같은 출력 형식으로 다시 주세요.",
    ]
    for f in failures:
        parts += ["```json", json.dumps(f["raw"], ensure_ascii=False, indent=1), "```", "검증 오류:"]
        parts += [f"- {e}" for e in f["errors"]]
    return "\n".join(parts)
