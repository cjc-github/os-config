"""内存事件总线：支撑 SSE 实时日志与运行事件推送。"""

from __future__ import annotations

import queue
import threading
from collections import deque


class EventBus:
    def __init__(self, capacity: int = 2000):
        self._lock = threading.Lock()
        self._events: deque[tuple[int, str, dict]] = deque(maxlen=capacity)
        self._next_id = 0
        self._subscribers: set[queue.Queue] = set()

    def publish(self, name: str, data: dict) -> tuple[int, str, dict]:
        with self._lock:
            self._next_id += 1
            item = (self._next_id, name, data)
            self._events.append(item)
            subscribers = list(self._subscribers)
        for sub in subscribers:
            try:
                sub.put_nowait(item)
            except queue.Full:
                pass
        return item

    def subscribe(self) -> tuple[queue.Queue, list[tuple[int, str, dict]]]:
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            backlog = list(self._events)
            self._subscribers.add(q)
        return q, backlog

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)
