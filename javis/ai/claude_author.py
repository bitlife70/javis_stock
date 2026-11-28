"""Claude로 전략 만들기 — 구독 계정으로 로그인한 Claude Code CLI를 사용한다.

API 키 과금이 아니라 Claude 구독(Pro/Max)을 쓰기 위해, 이 서버가 설치된 PC의
`claude` 명령을 비대화형(`claude -p`)으로 호출한다. 준비 방법:

    1) Claude Code 설치 후 터미널에서 `claude` 실행 → `/login` 으로 구독 계정 로그인
    2) 화면 없는 서버라면 `claude setup-token` 으로 발급한 토큰을
       환경변수 CLAUDE_CODE_OAUTH_TOKEN 에 설정

Claude는 전략을 코드가 아닌 JSON(전략 DSL)으로만 돌려주며, 도구 사용은 모두 꺼 둔다.
받은 전략은 스키마 검증과 시험 계산을 통과해야 하고, 실패하면 오류를 알려 한 번 더 고치게 한다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from javis.ai.prompt import SYSTEM_PROMPT, build_prompt, build_repair_prompt
from javis.strategy.compiler import validate_strategy
from javis.strategy.schema import ID_RE, StrategyError, StrategySpec, parse_strategy
from javis.timeutil import TIMEFRAMES

INSTALL_HINT = (
    "Claude Code가 설치되어 있지 않습니다. https://claude.com/claude-code 안내에 따라 설치한 뒤 "
    "터미널에서 `claude`를 실행해 구독 계정으로 로그인(/login)하세요."
)
LOGIN_HINT = (
    "Claude 로그인이 필요합니다. 서버 PC의 터미널에서 `claude`를 실행해 /login 하거나, "
    "`claude setup-token`으로 발급한 토큰을 CLAUDE_CODE_OAUTH_TOKEN 환경변수에 설정하세요."
)


class ClaudeError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code  # not_installed | not_logged_in | timeout | failed | bad_output
        super().__init__(message)


def extract_json(text: str) -> dict:
    """응답 텍스트에서 첫 번째 JSON 객체를 꺼낸다 (코드 블록·앞뒤 설명이 섞여 있어도 동작)."""
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            obj, _ = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            pos = text.find("{", pos + 1)
            continue
        if isinstance(obj, dict):
            return obj
        pos = text.find("{", pos + 1)
    raise ClaudeError("bad_output", "Claude 응답에서 JSON을 찾지 못했습니다")


class ClaudeAuthor:
    def __init__(self, bin_name: str = "claude", model: str | None = None, timeout: int = 300,
                 workdir: Path | None = None, use_api_key: bool = False):
        self.bin_name = bin_name
        self.model = model
        self.timeout = timeout
        self.workdir = workdir
        self.use_api_key = use_api_key

    # --- CLI 호출 -----------------------------------------------------------
    def _exe(self) -> str:
        exe = shutil.which(self.bin_name)
        if exe is None:
            raise ClaudeError("not_installed", INSTALL_HINT)
        return exe

    def _env(self) -> dict:
        env = os.environ.copy()
        if not self.use_api_key:
            # API 키가 있으면 CLI가 구독 대신 API 과금으로 동작하므로 제거한다
            env.pop("ANTHROPIC_API_KEY", None)
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
        return env

    def status(self) -> dict:
        """CLI 설치·로그인 상태."""
        try:
            exe = self._exe()
        except ClaudeError as e:
            return {"installed": False, "logged_in": False, "message": str(e)}
        out = {"installed": True, "logged_in": False, "bin": exe, "model": self.model or "기본값"}
        try:
            proc = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=30, env=self._env(), stdin=subprocess.DEVNULL)
            info = json.loads(proc.stdout)
            out["logged_in"] = bool(info.get("loggedIn"))
            out["auth_method"] = info.get("authMethod")
        except (subprocess.SubprocessError, OSError, json.JSONDecodeError):
            out["message"] = "로그인 상태를 확인하지 못했습니다"
            return out
        if not out["logged_in"]:
            out["message"] = LOGIN_HINT
        return out

    def _run(self, prompt: str) -> dict:
        cmd = [
            self._exe(), "-p",
            "--output-format", "json",
            "--tools", "",  # 도구 사용 없음: 텍스트(JSON) 응답만 받는다
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--system-prompt", SYSTEM_PROMPT,
        ]
        if self.model:
            cmd += ["--model", self.model]
        cwd = None
        if self.workdir is not None:
            self.workdir.mkdir(parents=True, exist_ok=True)
            cwd = str(self.workdir)
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=self.timeout, cwd=cwd, env=self._env())
        except subprocess.TimeoutExpired:
            raise ClaudeError("timeout", f"Claude 응답이 {self.timeout}초 안에 오지 않았습니다") from None
        except OSError as e:
            raise ClaudeError("failed", f"Claude 실행 실패: {e}") from None
        try:
            envelope = json.loads(proc.stdout)
        except json.JSONDecodeError:
            detail = (proc.stderr or proc.stdout or "").strip()[-400:]
            if any(k in detail.lower() for k in ("login", "auth", "api key", "credential")):
                raise ClaudeError("not_logged_in", LOGIN_HINT) from None
            raise ClaudeError("failed", f"Claude 실행 오류(종료 코드 {proc.returncode}): {detail or '출력 없음'}") from None
        if not isinstance(envelope, dict) or envelope.get("is_error") or envelope.get("subtype") not in (None, "success"):
            detail = str(envelope.get("result") or envelope.get("subtype") or "")[:400] if isinstance(envelope, dict) else ""
            if any(k in detail.lower() for k in ("login", "auth", "api key", "credential")):
                raise ClaudeError("not_logged_in", LOGIN_HINT)
            raise ClaudeError("failed", f"Claude가 오류를 반환했습니다: {detail or '알 수 없는 오류'}")
        return envelope

    # --- 전략 생성 ----------------------------------------------------------
    def generate(
        self,
        request: str,
        market: str = "any",
        timeframe: str | None = None,
        count: int = 1,
        existing_ids: list[str] | None = None,
        base: dict | None = None,
        feedback: dict | None = None,
        progress=None,
    ) -> dict:
        """전략 초안을 만든다.

        반환: {"strategies": [StrategySpec], "notes": str, "problems": [{id, errors}], "usage": {...}}
        """
        request = (request or "").strip()
        if not request:
            raise ClaudeError("failed", "요청 내용을 입력하세요")
        if timeframe is not None and timeframe not in TIMEFRAMES:
            raise ClaudeError("failed", f"지원하지 않는 타임프레임: {timeframe}")
        count = max(1, min(int(count), 5))
        existing = list(existing_ids or [])
        prompt = build_prompt(request, market, timeframe, count, existing, base, feedback)

        usage = {"calls": 0, "duration_ms": 0, "models": []}
        specs: list[StrategySpec] = []
        notes = ""
        failures: list[dict] = []
        current = prompt
        for attempt in range(2):
            if progress:
                progress("Claude가 전략을 설계하는 중…" if attempt == 0 else "검증 오류를 Claude가 수정하는 중…")
            envelope = self._run(current)
            usage["calls"] += 1
            usage["duration_ms"] += int(envelope.get("duration_ms") or 0)
            for model in (envelope.get("modelUsage") or {}):
                if model not in usage["models"]:
                    usage["models"].append(model)
            payload = extract_json(str(envelope.get("result") or ""))
            items = payload.get("strategies")
            if isinstance(payload.get("notes"), str) and payload["notes"].strip():
                notes = payload["notes"].strip()
            if not isinstance(items, list):
                items = [payload] if "entry" in payload else []
            failures = []
            for raw in items[: count * 2]:
                if not isinstance(raw, dict):
                    continue
                spec, errors = self._accept(raw, market, timeframe, existing + [s.id for s in specs])
                if spec is not None:
                    specs.append(spec)
                else:
                    failures.append({"raw": raw, "errors": errors})
            if not failures or len(specs) >= count:
                break
            current = build_repair_prompt(prompt, failures)
        if not specs and not failures:
            raise ClaudeError("bad_output", "Claude 응답에 전략이 없습니다")
        return {
            "strategies": specs[:count],
            "notes": notes,
            "problems": [{"id": f["raw"].get("id"), "errors": f["errors"]} for f in failures] if len(specs) < count else [],
            "usage": usage,
        }

    @staticmethod
    def _accept(raw: dict, market: str, timeframe: str | None, taken: list[str]) -> tuple[StrategySpec | None, list[str]]:
        data = dict(raw)
        data["author"] = "claude"
        data["schema_version"] = 1
        if market in ("stock", "crypto"):
            data["market"] = market
        if timeframe:
            data["timeframe"] = timeframe
        base_id = str(data.get("id") or "")
        if ID_RE.match(base_id) and base_id in taken:
            n = 2
            while f"{base_id[:44]}_{n}" in taken:
                n += 1
            data["id"] = f"{base_id[:44]}_{n}"
        try:
            spec = parse_strategy(data)
            validate_strategy(spec)
        except StrategyError as e:
            return None, e.errors
        return spec, []
