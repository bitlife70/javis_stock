"""명령줄 인터페이스.

    python -m javis serve                       # 웹 서버 + 자동매매 엔진 실행
    python -m javis strategy list               # 전략 목록
    python -m javis strategy validate FILE      # 전략 JSON 검증
    python -m javis strategy guide              # 전략 JSON 작성 설명서(지표 목록 포함)
    python -m javis backtest ID_OR_FILE         # 백테스트
    python -m javis explore --market crypto     # 전략 탐색
    python -m javis ai "요청 내용" --save       # Claude(구독)로 전략 생성
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from javis.config import LOOPBACK_HOSTS, Settings


def _load_spec(settings: Settings, ref: str):
    from javis.strategy.compiler import validate_strategy
    from javis.strategy.schema import parse_strategy
    from javis.strategy.store import StrategyStore

    path = Path(ref)
    if path.suffix == ".json" and path.is_file():
        spec = parse_strategy(json.loads(path.read_text(encoding="utf-8")))
        validate_strategy(spec)
        return spec
    return StrategyStore(settings.strategies_dir).get(ref)[1]


def _print_metrics(m: dict) -> None:
    rows = [
        ("총 수익률", f"{m['total_return_pct']:+.2f}%"),
        ("단순 보유(벤치마크)", "-" if m["benchmark_return_pct"] is None else f"{m['benchmark_return_pct']:+.2f}%"),
        ("연환산 수익률", "-" if m["cagr_pct"] is None else f"{m['cagr_pct']:+.2f}%"),
        ("최대 낙폭(MDD)", f"-{m['mdd_pct']:.2f}%"),
        ("샤프 지수", "-" if m["sharpe"] is None else f"{m['sharpe']:.2f}"),
        ("거래 수", str(m["n_trades"])),
        ("승률", "-" if m["win_rate_pct"] is None else f"{m['win_rate_pct']:.1f}%"),
        ("손익비(PF)", "-" if m["profit_factor"] is None else f"{m['profit_factor']:.2f}"),
        ("평균 손익", "-" if m["avg_trade_pct"] is None else f"{m['avg_trade_pct']:+.2f}%"),
        ("시장 노출", f"{m['exposure_pct']:.1f}%"),
        ("수수료·세금", f"{m['fees_paid']:,.0f}원"),
    ]
    for label, value in rows:
        print(f"  {label:<20s} {value}")


def cmd_serve(args, settings: Settings) -> int:
    import uvicorn

    from javis.api.app import create_app

    host = args.host or settings.host
    port = args.port or settings.port
    if host not in LOOPBACK_HOSTS and not settings.auth_enabled:
        print(
            "오류: 외부에서 접속할 수 있는 주소로 열려면 비밀번호가 필요합니다.\n"
            "      .env 파일에 JAVIS_PASSWORD=<비밀번호> 를 설정한 뒤 다시 실행하세요.",
            file=sys.stderr,
        )
        return 2
    if not settings.auth_enabled:
        print("안내: 비밀번호 없이 이 PC(127.0.0.1)에서만 접속할 수 있는 상태로 실행합니다.")
    print(f"Javis Stock 실행: http://{'localhost' if host in LOOPBACK_HOSTS else host}:{port}  (가상 연결 모드)")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="warning", timeout_graceful_shutdown=3)
    return 0


def cmd_strategy(args, settings: Settings) -> int:
    from javis.strategy.describe import describe_strategy
    from javis.strategy.schema import StrategyError
    from javis.strategy.store import StrategyStore

    store = StrategyStore(settings.strategies_dir)
    if args.action == "guide":
        from javis.ai.prompt import strategy_guide

        print(strategy_guide())
        return 0
    if args.action == "list":
        specs, invalid = store.load_all()
        for source, spec in specs.values():
            print(f"{spec.id:28s} {spec.timeframe:4s} {spec.market:6s} [{source}] {spec.name}")
        for item in invalid:
            print(f"! {item['file']}: {'; '.join(item['errors'])}")
        return 0
    if not args.target:
        print("전략 id 또는 JSON 파일 경로가 필요합니다", file=sys.stderr)
        return 2
    try:
        spec = _load_spec(settings, args.target)
    except StrategyError as e:
        print("검증 실패:")
        for err in e.errors:
            print(f"  - {err}")
        return 1
    except (KeyError, json.JSONDecodeError) as e:
        print(f"불러오기 실패: {e}", file=sys.stderr)
        return 1
    d = describe_strategy(spec)
    print(f"검증 통과: {spec.id} — {spec.name} ({spec.market}, {spec.timeframe})")
    print(f"  진입: {d['entry_text']}")
    print(f"  청산: {d['exit_text'] or '(조건 없음)'}")
    print(f"  리스크: {' / '.join(d['risk'])}")
    if args.action == "show":
        print(json.dumps(spec.to_json_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_backtest(args, settings: Settings) -> int:
    from javis.backtest.engine import load_data, run_backtest
    from javis.brokers.rules import rules_for
    from javis.data.simfeed import SimFeed
    from javis.strategy.compiler import warmup_bars
    from javis.strategy.schema import StrategyError

    try:
        spec = _load_spec(settings, args.strategy)
    except StrategyError as e:
        print("검증 실패:\n" + "\n".join(f"  - {x}" for x in e.errors))
        return 1
    feed = SimFeed()
    kind = args.market or ("crypto" if spec.market == "crypto" else "stock")
    symbols = args.symbols or [s.symbol for s in feed.symbols(kind)]
    tf = args.timeframe or spec.timeframe
    bars = args.bars or (500 if tf == "1d" else 2000)
    params = json.loads(args.params) if args.params else None
    data = load_data(feed, symbols, tf, int(time.time()), bars + warmup_bars(spec, params))
    longest = max(data.values(), key=len)
    start_ts = int(longest["ts"].iloc[-bars]) if len(longest) > bars else None
    result = run_backtest(spec, data, rules_for(kind), params, args.capital, start_ts=start_ts)
    print(f"{spec.name} — {kind} {len(symbols)}종목, {tf} {bars}봉 (가상 시세)")
    _print_metrics(result.metrics)
    return 0


def cmd_explore(args, settings: Settings) -> int:
    from javis.backtest.engine import load_data
    from javis.brokers.rules import rules_for
    from javis.data.simfeed import SimFeed
    from javis.explore.search import ExploreConfig, explore
    from javis.strategy.store import StrategyStore

    feed = SimFeed()
    store = StrategyStore(settings.strategies_dir)
    specs = [spec for _, spec in store.list() if spec.market in ("any", args.market)]
    symbols = [s.symbol for s in feed.symbols(args.market)]
    now = int(time.time())
    cache: dict = {}

    def load(tf: str):
        if tf not in cache:
            cache[tf] = load_data(feed, symbols, tf, now, 750 if tf == "1d" else 3000)
        return cache[tf]

    def progress(done: int, total: int, message: str) -> None:
        print(f"\r  {done}/{total} {message:<40s}", end="", file=sys.stderr, flush=True)

    rows = explore(specs, load, rules_for(args.market), ExploreConfig(trials=args.trials, objective=args.objective),
                   progress=progress)
    print(file=sys.stderr)
    print(f"{'순위':>3s} {'전략':28s} {'점수':>6s} {'학습':>6s} {'검증':>6s} {'수익률':>8s} {'MDD':>6s} {'거래':>4s}  파라미터")
    for r in rows:
        if "error" in r:
            print(f"  - {r['strategy_id']}: {r['error']}")
            continue
        f = r["full"]
        flag = " *과최적화 의심" if r["overfit"] else ""
        print(f"{r['rank']:>3d} {r['strategy_id']:28s} {r['score']:6.2f} {r['score_is']:6.2f} {r['score_oos']:6.2f} "
              f"{f['total_return_pct']:+7.2f}% {f['mdd_pct']:5.1f}% {f['n_trades']:4d}  {r['params']}{flag}")
    return 0


def cmd_ai(args, settings: Settings) -> int:
    from javis.ai.claude_author import ClaudeAuthor, ClaudeError
    from javis.strategy.describe import describe_strategy
    from javis.strategy.store import StrategyStore

    store = StrategyStore(settings.strategies_dir)
    author = ClaudeAuthor(settings.claude_bin, settings.claude_model, settings.claude_timeout,
                          settings.data_dir / "claude_workdir", settings.claude_use_api_key)
    try:
        result = author.generate(args.request, args.market, args.timeframe, args.count,
                                 [spec.id for _, spec in store.list()],
                                 progress=lambda msg: print(msg, file=sys.stderr))
    except ClaudeError as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1
    for spec in result["strategies"]:
        d = describe_strategy(spec)
        print(f"\n■ {spec.name} ({spec.id}, {spec.market}, {spec.timeframe})\n  {spec.description}")
        print(f"  진입: {d['entry_text']}\n  청산: {d['exit_text'] or '(조건 없음)'}\n  리스크: {' / '.join(d['risk'])}")
        if args.save:
            store.save(spec, overwrite=False)
            print(f"  → strategies/user/{spec.id}.json 저장")
    for problem in result["problems"]:
        print(f"\n! 검증에 실패한 전략 {problem['id']}: {'; '.join(problem['errors'])}")
    if result["notes"]:
        print(f"\nClaude 메모: {result['notes']}")
    return 0 if result["strategies"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="javis", description="기술적 분석 기반 자동매매 에이전트 시스템")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="웹 서버와 자동매매 엔진 실행")
    p.add_argument("--host")
    p.add_argument("--port", type=int)

    p = sub.add_parser("strategy", help="전략 목록·검증")
    p.add_argument("action", choices=["list", "validate", "show", "guide"])
    p.add_argument("target", nargs="?", help="전략 id 또는 JSON 파일")

    p = sub.add_parser("backtest", help="백테스트")
    p.add_argument("strategy", help="전략 id 또는 JSON 파일")
    p.add_argument("--market", choices=["stock", "crypto"])
    p.add_argument("--symbols", nargs="*")
    p.add_argument("--timeframe")
    p.add_argument("--bars", type=int)
    p.add_argument("--params", help='JSON, 예: \'{"fast": 10}\'')
    p.add_argument("--capital", type=float, default=10_000_000)

    p = sub.add_parser("explore", help="전략 탐색(파라미터 최적화 + 순위)")
    p.add_argument("--market", choices=["stock", "crypto"], default="stock")
    p.add_argument("--trials", type=int, default=20)
    p.add_argument("--objective", choices=["sharpe", "calmar", "return"], default="sharpe")

    p = sub.add_parser("ai", help="Claude(구독 로그인)로 전략 생성")
    p.add_argument("request", help="만들고 싶은 전략 설명")
    p.add_argument("--market", choices=["stock", "crypto", "any"], default="any")
    p.add_argument("--timeframe")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--save", action="store_true", help="검증 통과 시 strategies/user/에 저장")

    args = parser.parse_args(argv)
    settings = Settings.load()
    handler = {"serve": cmd_serve, "strategy": cmd_strategy, "backtest": cmd_backtest,
               "explore": cmd_explore, "ai": cmd_ai}[args.command]
    return handler(args, settings)


if __name__ == "__main__":
    raise SystemExit(main())
