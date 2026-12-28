"""结构化 JSONL 事件。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class EventEmitter:
    def __init__(self, events_file: Path | None = None):
        self.events_file = Path(events_file) if events_file else None
        if self.events_file:
            try:
                self.events_file.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    def emit(self, event: str, **fields) -> None:
        if not self.events_file:
            return
        payload = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "event": event,
            **fields,
        }
        try:
            with self.events_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass
