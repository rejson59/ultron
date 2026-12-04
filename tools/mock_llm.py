"""A tiny OpenAI-compatible chat server for end-to-end offline tests.

Run:  python tools/mock_llm.py [--port 8765]
It answers /v1/chat/completions with scripted JSON actions so Ultron's full
pipeline (LLM → tool call → result → answer) can be exercised without keys.
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORGE_REPLY = {
    "manifest": {
        "name": "count_words",
        "description": "Count words and characters in a text",
        "triggers": ["count words", "word count"],
        "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": []},
        "permissions": {"network": False, "files": "sandbox", "subprocess": False},
        "tags": ["text"],
    },
    "code": (
        "def execute(**kwargs):\n"
        "    text = kwargs.get('text') or kwargs.get('query') or ''\n"
        "    words = text.split()\n"
        "    return {'words': len(words), 'characters': len(text)}\n"
    ),
    "test_cases": [{"input": {"text": "hello world"}}, {"input": {}}],
}


def scripted_reply(messages):
    last = messages[-1]["content"]
    system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
    if "You are the Healer" in system:
        # deterministic self-heal demo: replace the injected bug with a real fix
        marker = "RAW FILE (line-numbered):\n```python\n"
        start = last.index(marker) + len(marker)
        block = last[start : last.index("\n```", start)]
        lines = [ln.split("| ", 1)[1] if "| " in ln else ln for ln in block.splitlines()]
        fixed = []
        for ln in lines:
            if "raise RuntimeError" in ln:
                indent = ln[: len(ln) - len(ln.lstrip())]
                fixed.append(indent + "pass")
            else:
                fixed.append(ln)
        return json.dumps({
            "replacement": "\n".join(fixed) + "\n",
            "explanation": "replace the injected exception with the intended addition",
            "confidence": 0.95,
        })
    if "TOOL RESULT for" in last:
        # after a tool call, answer in plain text
        if "ultron_forge_skill" in last:
            return "Skill written, verified in the Crucible and hot-loaded. Ask me to use it any time."
        if "ultron_list_skills" in last:
            return "Here is what I know how to do right now."
        return "Done."
    if "Forge" in system and "manifest" in system:
        return json.dumps(FORGE_REPLY)
    low = last.lower()
    if "which skills" in low or "list skills" in low or "jakie masz skille" in low:
        return json.dumps({"tool": "ultron_list_skills", "args": {}})
    if "forge" in low or "naucz się" in low:
        return json.dumps({"tool": "ultron_forge_skill", "args": {"goal": "count words in a text"}})
    return "I am Ultron. Configure a provider key and I will reason over your machine."


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        messages = body.get("messages", [])
        text = scripted_reply(messages)
        payload = {
            "id": "mock",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        if body.get("stream"):
            # Streaming is exercised by the phone PWA over WebSocket; the mock
            # must speak SSE or /ws would look broken during offline tests.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            for word in text.split(" "):
                chunk = {
                    "id": "mock", "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": {"content": word + " "}, "finish_reason": None}],
                }
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
