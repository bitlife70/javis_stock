"""서버 → 브라우저 실시간 이벤트(SSE) 버스.

엔진 스레드에서 publish하면 연결된 각 클라이언트의 asyncio 큐로 전달된다.
"""

from __future__ import annotations

import asyncio
import threading


class EventBus:
    def __init__(self):
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subs.add((asyncio.get_running_loop(), queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subs = {(loop, q) for loop, q in self._subs if q is not queue}

    def publish(self, kind: str, data: dict | None = None) -> None:
        message = {"type": kind, "data": data or {}}
        with self._lock:
            subs = list(self._subs)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(_offer, queue, message)
            except RuntimeError:
                pass  # 이벤트 루프가 이미 닫힘


def _offer(queue: asyncio.Queue, message: dict) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    queue.put_nowait(message)
