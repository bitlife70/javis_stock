"""전략 저장소 (JSON 파일).

  strategies/builtin/*.json  기본 제공 전략 (읽기 전용)
  strategies/user/*.json     사용자·Claude가 만든 전략

파일 기반이라 git으로 버전 관리할 수 있고, Claude Code 세션에서 직접 파일을 만들어도
곧바로 라이브러리에 나타난다.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from javis.strategy.compiler import validate_strategy
from javis.strategy.schema import ID_RE, StrategyError, StrategySpec, parse_strategy


class StrategyStore:
    def __init__(self, root: Path):
        self.builtin_dir = Path(root) / "builtin"
        self.user_dir = Path(root) / "user"
        self.user_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # 파일이 바뀌지 않았으면 다시 검증하지 않는다: {경로: (mtime_ns, size, spec | 오류 목록)}
        self._parsed: dict[Path, tuple[int, int, StrategySpec | list[str]]] = {}

    def _load_file(self, path: Path) -> StrategySpec | list[str]:
        stat = path.stat()
        cached = self._parsed.get(path)
        if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            return cached[2]
        try:
            spec = parse_strategy(json.loads(path.read_text(encoding="utf-8")))
            validate_strategy(spec)
            result: StrategySpec | list[str] = spec
        except StrategyError as e:
            result = e.errors
        except json.JSONDecodeError as e:
            result = [f"JSON 형식 오류: {e}"]
        self._parsed[path] = (stat.st_mtime_ns, stat.st_size, result)
        return result

    def _files(self):
        for source, directory in (("builtin", self.builtin_dir), ("user", self.user_dir)):
            if directory.is_dir():
                for path in sorted(directory.glob("*.json")):
                    yield source, path

    def load_all(self) -> tuple[dict[str, tuple[str, StrategySpec]], list[dict]]:
        """(유효한 전략 {id: (source, spec)}, 불러오지 못한 파일 목록)"""
        specs: dict[str, tuple[str, StrategySpec]] = {}
        invalid: list[dict] = []
        with self._lock:
            for source, path in self._files():
                try:
                    spec = self._load_file(path)
                except OSError as e:
                    invalid.append({"file": f"{source}/{path.name}", "errors": [f"파일을 읽을 수 없습니다: {e}"]})
                    continue
                if not isinstance(spec, StrategySpec):
                    invalid.append({"file": f"{source}/{path.name}", "errors": spec})
                    continue
                if spec.id in specs:
                    invalid.append({"file": f"{source}/{path.name}", "errors": [f"id 중복: {spec.id}"]})
                    continue
                specs[spec.id] = (source, spec)
        return specs, invalid

    def list(self) -> list[tuple[str, StrategySpec]]:
        specs, _ = self.load_all()
        return list(specs.values())

    def get(self, strategy_id: str) -> tuple[str, StrategySpec]:
        specs, _ = self.load_all()
        if strategy_id not in specs:
            raise KeyError(f"전략을 찾을 수 없습니다: {strategy_id}")
        return specs[strategy_id]

    def exists(self, strategy_id: str) -> bool:
        specs, _ = self.load_all()
        return strategy_id in specs

    def save(self, spec: StrategySpec, overwrite: bool = True) -> StrategySpec:
        """사용자 전략으로 저장. 기본 제공 전략과 같은 id는 쓸 수 없다."""
        validate_strategy(spec)
        with self._lock:
            if (self.builtin_dir / f"{spec.id}.json").exists():
                raise StrategyError(f"'{spec.id}'는 기본 제공 전략의 id입니다. 다른 id를 사용하세요")
            path = self.user_dir / f"{spec.id}.json"
            if path.exists() and not overwrite:
                raise StrategyError(f"이미 존재하는 전략 id: {spec.id}")
            path.write_text(
                json.dumps(spec.to_json_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        return spec

    def delete(self, strategy_id: str) -> None:
        if not ID_RE.match(strategy_id):
            raise KeyError(strategy_id)
        with self._lock:
            path = self.user_dir / f"{strategy_id}.json"
            if not path.exists():
                if (self.builtin_dir / f"{strategy_id}.json").exists():
                    raise StrategyError("기본 제공 전략은 삭제할 수 없습니다")
                raise KeyError(f"전략을 찾을 수 없습니다: {strategy_id}")
            path.unlink()

    def unique_id(self, base: str) -> str:
        """겹치지 않는 id를 만든다 (base, base_2, base_3, ...)."""
        specs, _ = self.load_all()
        if base not in specs:
            return base
        n = 2
        while f"{base[:44]}_{n}" in specs:
            n += 1
        return f"{base[:44]}_{n}"
