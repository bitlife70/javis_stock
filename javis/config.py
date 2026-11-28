"""환경 설정. `.env` 파일과 환경변수에서 읽는다."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def load_dotenv(path: Path) -> None:
    """아주 단순한 .env 로더 (KEY=VALUE, # 주석). 이미 설정된 환경변수는 덮어쓰지 않는다."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass
class Settings:
    data_dir: Path
    strategies_dir: Path
    host: str = "127.0.0.1"
    port: int = 8700
    password: str | None = None
    secret: str = ""
    # 가상 계좌 초기 예수금 (KRW)
    kis_initial_cash: float = 10_000_000
    upbit_initial_cash: float = 5_000_000
    # Claude Code CLI (구독 로그인 사용)
    claude_bin: str = "claude"
    claude_model: str | None = None
    claude_timeout: int = 300
    claude_use_api_key: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "javis.db"

    @property
    def auth_enabled(self) -> bool:
        return bool(self.password)

    @classmethod
    def load(cls, **overrides) -> "Settings":
        load_dotenv(ROOT / ".env")
        data_dir = Path(os.environ.get("JAVIS_DATA_DIR") or ROOT / "data")
        strategies_dir = Path(os.environ.get("JAVIS_STRATEGIES_DIR") or ROOT / "strategies")
        s = cls(
            data_dir=data_dir,
            strategies_dir=strategies_dir,
            host=os.environ.get("JAVIS_HOST", "127.0.0.1"),
            port=int(os.environ.get("JAVIS_PORT", "8700") or 8700),
            password=os.environ.get("JAVIS_PASSWORD") or None,
            secret=os.environ.get("JAVIS_SECRET", ""),
            kis_initial_cash=_env_float("JAVIS_KIS_CASH", 10_000_000),
            upbit_initial_cash=_env_float("JAVIS_UPBIT_CASH", 5_000_000),
            claude_bin=os.environ.get("JAVIS_CLAUDE_BIN", "claude"),
            claude_model=os.environ.get("JAVIS_CLAUDE_MODEL") or None,
            claude_timeout=int(os.environ.get("JAVIS_CLAUDE_TIMEOUT", "300") or 300),
            claude_use_api_key=os.environ.get("JAVIS_CLAUDE_USE_API_KEY", "") in ("1", "true", "yes"),
        )
        for key, value in overrides.items():
            if value is not None:
                setattr(s, key, value)
        s.data_dir.mkdir(parents=True, exist_ok=True)
        (s.strategies_dir / "user").mkdir(parents=True, exist_ok=True)
        if not s.secret:
            s.secret = _load_or_create_secret(s.data_dir / ".secret")
        return s


def _load_or_create_secret(path: Path) -> str:
    """세션 서명용 비밀키. 없으면 생성해 데이터 디렉터리에 보관한다."""
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = secrets.token_hex(32)
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value
