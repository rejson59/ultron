"""Screen vision, exposed as a skill."""
from __future__ import annotations

from typing import Any, Dict

from ultron import vision
from ultron.permissions import require


def execute(question: str = "", **_: Any) -> Dict[str, Any]:
    require("screen.capture")
    frame = vision.capture()
    # The pixels are returned as metadata only; describing them needs the model,
    # which the agent supplies through its own multimodal call.
    return {
        "captured": True,
        "frame": frame.to_dict(),
        "question": question,
        "hint": "The frame is ready; the agent attaches it to the next model turn.",
    }
