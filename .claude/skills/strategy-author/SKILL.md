---
name: strategy-author
description: Javis Stock 자동매매 시스템의 매매 전략(전략 DSL JSON)을 새로 만들거나 고칠 때 사용한다. "전략 만들어줘", "이 전략 개선해줘", "RSI랑 볼린저 조합 전략" 같은 요청에 쓴다.
---

# 전략 작성 절차

이 저장소의 전략은 코드가 아니라 `strategies/user/<id>.json` 파일(전략 DSL)이다.
파일을 저장하면 웹 화면의 전략 라이브러리에 바로 나타난다.

1. **설명서 읽기** — 문법과 사용 가능한 보조지표는 항상 아래 명령의 출력으로 확인한다
   (지표 레지스트리에서 자동 생성되므로 기억에 의존하지 말 것).

   ```bash
   python -m javis strategy guide
   ```

2. **참고** — 비슷한 기존 전략이 있으면 먼저 본다.

   ```bash
   python -m javis strategy list
   python -m javis strategy show <id>
   ```

3. **작성** — `strategies/user/<id>.json`에 쓴다. `author`는 `"claude"`로 둔다.
   `strategies/builtin/`의 파일은 고치지 않는다(개선판은 새 id로 user에 만든다).

4. **검증** — 통과할 때까지 오류를 고친다.

   ```bash
   python -m javis strategy validate strategies/user/<id>.json
   ```

5. **백테스트** — 신호가 실제로 나오는지, 비용을 감당하는지 확인한다.

   ```bash
   python -m javis backtest <id> --market stock     # 또는 crypto
   python -m javis backtest <id> --market crypto --params '{"이름": 값}'
   ```

6. **보고** — 전략의 의도, 진입/청산 규칙 요약, 백테스트 수치를 알려 준다.

## 꼭 지킬 것

- 거래 수가 0이거나 한 자릿수면 조건이 너무 엄격한 것이다. 조건을 줄이거나 `within`을 쓴다.
- 현재 시세는 **가상(합성) 데이터**다. 백테스트 수익률은 동작 확인용이며 실제 성과의 근거가 아니다.
  수익률을 높이려고 파라미터를 반복해서 끼워 맞추지 말고, 사용자에게 이 한계를 분명히 말한다.
- 미래 참조 금지: 돌파 조건은 `{"ref": "...", "offset": 1}`(직전 봉 기준)과 비교한다.
- 반드시 청산 방법(exit 조건 또는 risk의 손절·익절·추적손절·최대 보유 봉)을 둔다.
