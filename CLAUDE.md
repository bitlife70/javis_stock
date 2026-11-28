# Javis Stock

기술적 분석만으로 KOSPI·KOSDAQ 주식(한국투자증권)과 가상자산(업비트)을 자동매매하는 시스템.
현재는 **가상 연결 모드**: 시세는 합성 데이터, 주문은 가상 계좌에서만 체결된다.

## 명령

```bash
python -m javis serve                 # 웹 서버 + 매매 엔진 (http://localhost:8700)
python -m pytest                      # 전체 테스트
python -m javis strategy guide        # 전략 DSL 설명서 (지표 목록 자동 생성)
python -m javis strategy validate F   # 전략 JSON 검증
python -m javis backtest ID_OR_FILE   # 백테스트
python -m javis explore --market crypto
python -m javis ai "요청" --save      # Claude Code CLI(구독 로그인)로 전략 생성
```

## 구조

| 경로 | 역할 |
|---|---|
| `javis/data/` | 시세 인터페이스(`MarketData`)와 가상 시세(`SimFeed`) |
| `javis/indicators/` | 보조지표 구현 + 레지스트리(메타데이터가 검증·UI·프롬프트에 쓰임) |
| `javis/strategy/` | 전략 DSL: 스키마·검증(`schema`), 신호 계산(`compiler`), 설명(`describe`), 파일 저장소(`store`) |
| `javis/backtest/`, `javis/explore/` | 포트폴리오 백테스터, 파라미터 탐색(학습/검증 분리) |
| `javis/brokers/` | 브로커 인터페이스, 가상 체결(`PaperBroker`), KIS·업비트 규칙과 실연결 자리 |
| `javis/engine/` | 매매 엔진(`trader`), 리스크(`risk`), 시계·배속(`clock`) |
| `javis/ai/` | Claude 전략 생성: 프롬프트(`prompt`), `claude -p` 호출·검증·재시도(`claude_author`) |
| `javis/api/` | FastAPI 서버, 인증, SSE, 백그라운드 작업 |
| `javis/web/` | 빌드 없는 프런트엔드(Preact + htm, Lightweight Charts) |
| `strategies/builtin/` | 기본 제공 전략(읽기 전용) · `strategies/user/` 사용자·Claude 전략 |

## 지켜야 할 불변 조건

- **백테스터와 실시간 엔진의 체결 규칙은 같아야 한다**: 봉 마감에 판단 → 다음 봉 시가 체결,
  손절·익절은 봉 중 고가/저가로 판정(갭이면 시가, 동시 충족이면 손절 우선). 한쪽을 바꾸면 다른 쪽도 바꾼다.
- **지표·조건은 미래 데이터를 보면 안 된다.** 새 지표를 추가하면 `tests/test_indicators.py::test_no_lookahead`가
  자동으로 검사한다.
- 전략은 선언적 JSON만 허용한다. 전략 경로에 임의 코드 실행(eval, 사용자 파이썬)을 넣지 않는다.
- 봇 장부(`bots`, `bot_positions`)와 계좌(`accounts`, `positions`)의 합은 항상 일치해야 한다
  (`tests/test_engine.py`에서 확인).
- 가상 시세는 (종목, 시각)의 순수 함수다. 상태를 갖게 만들지 않는다.
- UI 문구·로그·오류 메시지는 한국어. 등락 색은 국내 관례(상승 빨강, 하락 파랑).
- 수익률을 화면에 낼 때는 가상 시세 기준임을 함께 표시한다.

## 전략 작성

전략을 만들거나 고쳐 달라는 요청은 `.claude/skills/strategy-author/SKILL.md` 절차를 따른다.

## 실제 API 연결 시

`javis/brokers/kis.py`, `javis/brokers/upbit.py` 상단의 구현 항목을 따른다. `Broker`와 `MarketData`
구현체만 추가하고 `create_brokers`·`AppState`에서 교체하면 엔진·전략·UI는 그대로 동작한다.
API 키는 `.env`에만 두고 저장소에 올리지 않는다.
