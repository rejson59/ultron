"""Long-term memory, behavioural rules and lessons.

Four stores live in one SQLite file:

- ``memories``  — facts and notes with keyword recall + access counting
- ``rules``     — behavioural directives learned from corrections; injected
                  into every system prompt, so behaviour changes without code edits
- ``lessons``   — what went wrong when a generated skill or patch failed;
                  consulted before the next synthesis, so mistakes don't repeat
- ``events``    — habit signals (what the user does, in what context)

Nothing here writes to the source tree.
"""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import memory_db_path
from .semantic import HybridIndex, expand_query

_STOPWORDS = {
    "a", "an", "the", "and", "or", "to", "for", "of", "in", "on", "at", "by", "with",
    "is", "are", "was", "were", "be", "been", "it", "this", "that", "these", "those",
    "i", "you", "he", "she", "we", "they", "my", "your", "our", "me", "us", "them",
    "do", "does", "did", "can", "could", "should", "would", "will", "shall", "may",
    "how", "what", "when", "where", "why", "who", "which", "please", "ultron",
}


def _keywords(text: str) -> List[str]:
    words = re.findall(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ_]{2,}", text.lower())
    return [w for w in words if w not in _STOPWORDS]


class Memory:
    """SQLite-backed memory with keyword recall."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else memory_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL DEFAULT 'fact',
                content TEXT NOT NULL,
                keywords TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'user',
                created_at REAL NOT NULL,
                accessed_at REAL NOT NULL,
                access_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS rules (
                id TEXT PRIMARY KEY,
                rule TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL DEFAULT 'general',
                origin TEXT NOT NULL DEFAULT 'user_correction',
                active INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS lessons (
                id TEXT PRIMARY KEY,
                topic TEXT NOT NULL,
                mistake TEXT NOT NULL,
                lesson TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger_event TEXT NOT NULL,
                action_taken TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
            """
        )
        self._conn.commit()

    # ── memories ────────────────────────────────────────────────────────
    def remember(self, content: str, kind: str = "fact", source: str = "user") -> Dict[str, Any]:
        content = (content or "").strip()
        if not content:
            return {"success": False, "message": "Nothing to remember."}
        mem_id = str(uuid.uuid4())[:12]
        now = time.time()
        self._conn.execute(
            "INSERT INTO memories (id, kind, content, keywords, source, created_at, accessed_at, access_count) VALUES (?,?,?,?,?,?,?,0)",
            (mem_id, kind, content, " ".join(_keywords(content)), source, now, now),
        )
        self._conn.commit()
        return {"success": True, "id": mem_id, "content": content, "kind": kind}

    def _semantic_index(self) -> HybridIndex:
        """Rebuild the hybrid index from SQLite on demand (cheap at this scale)."""
        index = HybridIndex()
        for row in self._conn.execute("SELECT * FROM memories").fetchall():
            index.add(row["id"], f"{row['kind']} {row['content']}", kind=row["kind"], content=row["content"], created_at=row["created_at"], access_count=row["access_count"])
        for row in self._conn.execute("SELECT * FROM lessons").fetchall():
            index.add(
                "lesson:" + row["id"],
                f"{row['topic']} {row['mistake']} {row['lesson']}",
                kind="lesson",
                topic=row["topic"],
                mistake=row["mistake"],
                content=row["lesson"],
                created_at=row["created_at"],
            )
        return index

    def recall_semantic(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Hybrid BM25 + semantic recall across memories and lessons."""
        index = self._semantic_index()
        hits = index.search(expand_query(query), limit=limit)
        out: List[Dict[str, Any]] = []
        for score, doc in hits:
            payload = dict(doc.payload)
            payload["score"] = round(score, 3)
            payload["text"] = doc.text
            out.append(payload)
        return out

    def recall(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        q_kw = set(_keywords(query))
        rows = self._conn.execute("SELECT * FROM memories").fetchall()
        scored = []
        for row in rows:
            kw = set((row["keywords"] or "").split())
            overlap = len(q_kw & kw)
            score = overlap * 2.0 + min(row["access_count"], 5) * 0.1
            if overlap == 0:
                # recency fallback for small memories
                age_days = (time.time() - row["created_at"]) / 86400
                score = max(0.0, 0.4 - age_days * 0.02)
            if score > 0:
                scored.append((score, dict(row)))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        results = []
        for _, row in scored[:limit]:
            self._conn.execute(
                "UPDATE memories SET accessed_at=?, access_count=access_count+1 WHERE id=?",
                (time.time(), row["id"]),
            )
            results.append(row)
        self._conn.commit()
        return results

    def forget(self, memory_id: str) -> bool:
        cur = self._conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        self._conn.commit()
        return cur.rowcount > 0

    # ── rules ───────────────────────────────────────────────────────────
    def add_rule(self, rule: str, category: str = "general", origin: str = "user_correction") -> Dict[str, Any]:
        rule = (rule or "").strip()
        if not rule:
            return {"success": False, "message": "Rule text cannot be empty."}
        now = time.time()
        existing = self._conn.execute("SELECT * FROM rules WHERE lower(rule)=lower(?)", (rule,)).fetchone()
        if existing:
            self._conn.execute("UPDATE rules SET active=1, updated_at=? WHERE id=?", (now, existing["id"]))
            self._conn.commit()
            return {"success": True, "id": existing["id"], "message": "Rule already known; re-activated."}
        rule_id = str(uuid.uuid4())[:10]
        self._conn.execute(
            "INSERT INTO rules (id, rule, category, origin, active, created_at, updated_at) VALUES (?,?,?,?,1,?,?)",
            (rule_id, rule, category, origin, now, now),
        )
        self._conn.commit()
        return {"success": True, "id": rule_id, "rule": rule}

    def rules(self, active_only: bool = True) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM rules" + (" WHERE active=1" if active_only else "") + " ORDER BY created_at"
        return [dict(r) for r in self._conn.execute(sql).fetchall()]

    def deactivate_rule(self, rule_id: str) -> bool:
        cur = self._conn.execute("UPDATE rules SET active=0, updated_at=? WHERE id=?", (time.time(), rule_id))
        self._conn.commit()
        return cur.rowcount > 0

    # ── lessons ─────────────────────────────────────────────────────────
    def learn_lesson(self, topic: str, mistake: str, lesson: str) -> Dict[str, Any]:
        lesson_id = str(uuid.uuid4())[:10]
        self._conn.execute(
            "INSERT INTO lessons (id, topic, mistake, lesson, created_at) VALUES (?,?,?,?,?)",
            (lesson_id, topic, mistake, lesson, time.time()),
        )
        self._conn.commit()
        return {"success": True, "id": lesson_id}

    def relevant_lessons(self, topic: str, limit: int = 5) -> List[Dict[str, Any]]:
        topic_kw = set(_keywords(topic))
        rows = self._conn.execute("SELECT * FROM lessons ORDER BY created_at DESC LIMIT 200").fetchall()
        scored = []
        for row in rows:
            row_kw = set(_keywords(f"{row['topic']} {row['mistake']} {row['lesson']}"))
            overlap = len(topic_kw & row_kw)
            if overlap:
                scored.append((overlap, dict(row)))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in scored[:limit]]

    # ── habits ──────────────────────────────────────────────────────────
    def record_event(self, trigger: str, action: str) -> None:
        self._conn.execute(
            "INSERT INTO events (trigger_event, action_taken, created_at) VALUES (?,?,?)",
            (trigger, action, time.time()),
        )
        self._conn.commit()

    def habit_suggestion(self, trigger: str, min_frequency: int = 3) -> Optional[str]:
        row = self._conn.execute(
            "SELECT action_taken, COUNT(*) AS n FROM events WHERE lower(trigger_event)=lower(?) GROUP BY action_taken ORDER BY n DESC LIMIT 1",
            (trigger,),
        ).fetchone()
        if row and row["n"] >= min_frequency:
            return f"You usually do '{row['action_taken']}' when '{trigger}' happens."
        return None

    # ── prompt assembly ─────────────────────────────────────────────────
    def build_context(self, query: str) -> str:
        """A compact context block for the system prompt."""
        parts: List[str] = []
        # The person comes first. Everything below is about the work; this is
        # about who the work is for, and it is the only block that is allowed
        # to say "nothing is known" instead of being omitted.
        try:
            from . import owner as owner_module

            parts.append(owner_module.load().prompt_block())
        except Exception:
            pass
        rules = self.rules()
        if rules:
            parts.append("LEARNED RULES (follow these):\n" + "\n".join(f"- {r['rule']}" for r in rules))
        memories = self.recall(query, limit=5)
        if memories:
            parts.append("RELEVANT MEMORY:\n" + "\n".join(f"- [{m['kind']}] {m['content']}" for m in memories))
        lessons = self.relevant_lessons(query, limit=3)
        if lessons:
            parts.append("LESSONS FROM PAST FAILURES:\n" + "\n".join(f"- when {l['mistake']} → {l['lesson']}" for l in lessons))
        return "\n\n".join(parts)

    def skill_usage(self) -> Dict[str, int]:
        """How many times each skill has answered, from the events table.

        The trigger is written as ``skill:<name>``; anything else in the table
        is a chat or a forge and is not a skill. Reading it here rather than
        keeping a second counter means the sidebar cannot disagree with the
        audit trail — they are the same rows.
        """
        rows = self._conn.execute(
            "SELECT trigger_event, COUNT(*) FROM events "
            "WHERE trigger_event LIKE 'skill:%' GROUP BY trigger_event"
        ).fetchall()
        return {
            str(trigger)[len("skill:"):]: int(count)
            for trigger, count in rows
            if trigger
        }

    def last_used(self) -> Dict[str, float]:
        """When each skill last answered, as a Unix timestamp."""
        rows = self._conn.execute(
            "SELECT trigger_event, MAX(created_at) FROM events "
            "WHERE trigger_event LIKE 'skill:%' GROUP BY trigger_event"
        ).fetchall()
        out: Dict[str, float] = {}
        for trigger, stamp in rows:
            if trigger and stamp is not None:
                out[str(trigger)[len("skill:"):]] = float(stamp)
        return out

    def stats(self) -> Dict[str, int]:
        def count(table: str) -> int:
            return int(self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return {"memories": count("memories"), "rules": count("rules"), "lessons": count("lessons"), "events": count("events")}

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Memory":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
