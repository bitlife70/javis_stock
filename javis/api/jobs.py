"""오래 걸리는 작업(전략 탐색, Claude 전략 생성)을 백그라운드에서 돌리고 진행 상황을 제공한다."""

from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Callable


class Job:
    def __init__(self, kind: str, request: dict):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.request = request
        self.status = "queued"  # queued | running | done | error | cancelled
        self.progress = 0.0
        self.message = ""
        self.result = None
        self.error: str | None = None
        self.created = time.time()
        self.updated = self.created
        self.cancel = threading.Event()

    def set_progress(self, progress: float, message: str = "") -> None:
        self.progress = max(0.0, min(float(progress), 1.0))
        if message:
            self.message = message
        self.updated = time.time()

    def to_dict(self, with_result: bool = True) -> dict:
        d = {
            "id": self.id, "kind": self.kind, "status": self.status, "progress": round(self.progress, 3),
            "message": self.message, "error": self.error, "created": self.created, "updated": self.updated,
            "request": self.request,
        }
        if with_result:
            d["result"] = self.result
        return d


class JobManager:
    def __init__(self, db, events=None, workers: int = 2, keep: int = 30):
        self.db = db
        self.events = events
        self.keep = keep
        self._jobs: dict[str, Job] = {}
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="javis-job")
        self._lock = threading.Lock()
        # 서버가 꺼지면서 끝나지 못한 작업 정리
        db.execute(
            "UPDATE jobs SET status = 'error', error = '서버 재시작으로 중단되었습니다' "
            "WHERE status IN ('queued', 'running')"
        )

    def submit(self, kind: str, request: dict, fn: Callable[[Job], object]) -> Job:
        job = Job(kind, request)
        with self._lock:
            self._jobs[job.id] = job
        self._persist(job)
        self._pool.submit(self._run, job, fn)
        return job

    def _run(self, job: Job, fn: Callable[[Job], object]) -> None:
        job.status = "running"
        job.updated = time.time()
        try:
            job.result = fn(job)
            job.status = "cancelled" if job.cancel.is_set() else "done"
            job.progress = 1.0
        except Exception as e:  # noqa: BLE001 - 작업 실패는 상태로 보고한다
            job.status = "error"
            job.error = str(e) or type(e).__name__
            traceback.print_exc()
        job.updated = time.time()
        self._persist(job)
        if self.events is not None:
            self.events.publish("job", {"id": job.id, "kind": job.kind, "status": job.status})

    def _persist(self, job: Job) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO jobs (id, kind, status, created, updated, progress, message, request_json, "
            "result_json, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job.id, job.kind, job.status, job.created, job.updated, job.progress, job.message,
             json.dumps(job.request, ensure_ascii=False),
             json.dumps(job.result, ensure_ascii=False) if job.result is not None else None, job.error),
        )
        self.db.execute(
            "DELETE FROM jobs WHERE kind = ? AND id NOT IN (SELECT id FROM jobs WHERE kind = ? ORDER BY created DESC LIMIT ?)",
            (job.kind, job.kind, self.keep),
        )

    @staticmethod
    def _row_to_dict(row: dict, with_result: bool) -> dict:
        d = {
            "id": row["id"], "kind": row["kind"], "status": row["status"], "progress": row["progress"],
            "message": row["message"], "error": row["error"], "created": row["created"], "updated": row["updated"],
            "request": json.loads(row["request_json"] or "{}"),
        }
        if with_result:
            d["result"] = json.loads(row["result_json"]) if row["result_json"] else None
        return d

    def get(self, job_id: str) -> dict | None:
        job = self._jobs.get(job_id)
        if job is not None:
            return job.to_dict()
        row = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return self._row_to_dict(row, True) if row else None

    def list(self, kind: str, limit: int = 10) -> list[dict]:
        rows = self.db.query("SELECT * FROM jobs WHERE kind = ? ORDER BY created DESC LIMIT ?", (kind, limit))
        out = []
        for row in rows:
            job = self._jobs.get(row["id"])
            out.append(job.to_dict(with_result=False) if job is not None else self._row_to_dict(row, False))
        return out

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.status not in ("queued", "running"):
            return False
        job.cancel.set()
        return True

    def shutdown(self) -> None:
        for job in self._jobs.values():
            job.cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
