"""Claude 전략 생성: CLI 호출부를 가짜 실행 파일로 대체해 검증한다."""

import json
import stat
import sys

import pytest

from javis.ai.claude_author import ClaudeAuthor, ClaudeError, extract_json
from javis.ai.prompt import build_prompt, strategy_guide
from javis.indicators import REGISTRY

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="가짜 CLI는 POSIX 실행 파일로 만든다")

GOOD = {
    "id": "ai_rsi", "name": "AI RSI", "description": "테스트", "market": "any", "timeframe": "1d",
    "indicators": [{"id": "rsi", "type": "rsi", "params": {"period": "$p"}}],
    "params": {"p": {"default": 14, "min": 7, "max": 21, "step": 7, "type": "int"}},
    "entry": {"all": [{"left": "rsi", "op": "<", "right": 30}]},
    "exit": {"any": [{"left": "rsi", "op": ">", "right": 60}]},
    "risk": {"stop_loss_pct": 5},
}
BAD = {**GOOD, "id": "ai_bad", "indicators": [{"id": "rsi", "type": "rsi_magic"}]}


def fake_cli(tmp_path, replies, exit_code=0):
    """호출될 때마다 replies를 순서대로 돌려주는 가짜 claude 실행 파일."""
    state = tmp_path / "calls.json"
    state.write_text(json.dumps({"n": 0, "argv": [], "stdin": []}))
    script = tmp_path / "claude"
    script.write_text(f"""#!{sys.executable}
import json, os, sys
state = {str(state)!r}
replies = {json.dumps(replies)!r}
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True, "authMethod": "claude.ai"}}))
    sys.exit(0)
s = json.load(open(state))
s["argv"].append(sys.argv[1:]); s["stdin"].append(sys.stdin.read())
s["env_key"] = os.environ.get("ANTHROPIC_API_KEY")
i = s["n"]; s["n"] += 1
json.dump(s, open(state, "w"))
out = json.loads(replies)[min(i, len(json.loads(replies)) - 1)]
if isinstance(out, str):
    sys.stderr.write(out); sys.exit({exit_code or 1})
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "duration_ms": 1200,
                  "result": out["text"], "modelUsage": {{"claude-test": {{}}}}}}))
""")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script), state


def test_prompt_lists_every_indicator_and_request():
    guide = strategy_guide()
    for key in REGISTRY:
        assert f"| {key} |" in guide
    p = build_prompt("거래량 돌파 전략", "crypto", "1h", 2, ["golden_cross"], base=GOOD, feedback={"total_return_pct": -3})
    assert "거래량 돌파 전략" in p and '"crypto"' in p and "golden_cross" in p and "ai_rsi" in p and "total_return_pct" in p


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('설명입니다.\n```json\n{"a": {"b": [1, 2]}}\n```\n끝') == {"a": {"b": [1, 2]}}
    assert extract_json('중괄호 {깨진} 뒤에 {"ok": true}') == {"ok": True}
    with pytest.raises(ClaudeError):
        extract_json("JSON 없음")


def test_generate_success_uses_subscription_login(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    exe, state = fake_cli(tmp_path, [{"text": "```json\n" + json.dumps({"strategies": [GOOD], "notes": "메모"}) + "\n```"}])
    author = ClaudeAuthor(bin_name=exe, workdir=tmp_path / "work")
    assert author.status()["logged_in"] is True
    result = author.generate("RSI 전략", market="crypto", timeframe="1h", existing_ids=["ai_rsi"])
    spec = result["strategies"][0]
    # 요청한 시장·타임프레임을 강제하고, 겹치는 id는 바꾸고, 작성자를 표시한다
    assert (spec.id, spec.market, spec.timeframe, spec.author) == ("ai_rsi_2", "crypto", "1h", "claude")
    assert result["notes"] == "메모" and result["problems"] == [] and result["usage"]["models"] == ["claude-test"]
    calls = json.loads(state.read_text())
    argv = calls["argv"][0]
    assert argv[0] == "-p" and argv[argv.index("--tools") + 1] == "" and "--no-session-persistence" in argv
    assert "RSI 전략" in calls["stdin"][0]
    assert calls["env_key"] is None  # API 키를 넘기지 않아 구독 로그인이 쓰인다


def test_generate_repairs_invalid_strategy(tmp_path):
    exe, state = fake_cli(tmp_path, [
        {"text": json.dumps({"strategies": [BAD]})},
        {"text": json.dumps({"strategies": [{**GOOD, "id": "ai_fixed"}], "notes": "수정"})},
    ])
    result = ClaudeAuthor(bin_name=exe).generate("아무 전략")
    assert [s.id for s in result["strategies"]] == ["ai_fixed"] and result["usage"]["calls"] == 2
    second = json.loads(state.read_text())["stdin"][1]
    assert "알 수 없는 지표" in second and "rsi_magic" in second  # 검증 오류를 Claude에게 되돌려 준다


def test_generate_reports_unfixable_and_errors(tmp_path):
    exe, _ = fake_cli(tmp_path, [{"text": json.dumps({"strategies": [BAD]})}])
    result = ClaudeAuthor(bin_name=exe).generate("아무 전략")
    assert result["strategies"] == [] and result["problems"][0]["id"] == "ai_bad"
    with pytest.raises(ClaudeError) as e:
        ClaudeAuthor(bin_name=str(tmp_path / "missing-claude")).generate("x 전략")
    assert e.value.code == "not_installed"
    exe2, _ = fake_cli(tmp_path, ["Invalid API key · Please run /login"])
    with pytest.raises(ClaudeError) as e:
        ClaudeAuthor(bin_name=exe2).generate("x 전략")
    assert e.value.code == "not_logged_in"
    with pytest.raises(ClaudeError):
        ClaudeAuthor(bin_name=exe2).generate("  ")
