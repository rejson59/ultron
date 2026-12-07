"""A transcript in, a record out. No microphone, no upload."""
from __future__ import annotations

from typing import Any, Dict

from ultron import meeting
from ultron.permissions import require


def execute(transcript: str = "", path: str = "", title: str = "", **_: Any) -> Dict[str, Any]:
    require("files.read")
    if path:
        record = meeting.from_file(path, title=title)
    else:
        record = meeting.record(transcript, title=title)
    payload = record.to_dict()
    payload["text"] = record.as_text()
    payload["advice"] = meeting.advise(record)
    return payload
