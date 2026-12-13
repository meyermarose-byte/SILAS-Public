"""Local conversation archive and explicitly user-authored memories."""
from contextlib import contextmanager
import json
import re
import sqlite3

from .command import DeviceReply
from .research import SECRET


class Memory:
    def __init__(self, path, enabled=True, protected=()):
        self.path = path
        self.enabled = enabled
        self.protected = tuple(value for value in protected if value)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS exchanges (
                    id INTEGER PRIMARY KEY, conversation INTEGER NOT NULL,
                    user_text TEXT NOT NULL, answer TEXT NOT NULL,
                    provenance TEXT NOT NULL, sources TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS media_favorites (
                    key TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                    value TEXT NOT NULL, destination TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
                INSERT OR IGNORE INTO settings VALUES ('conversation', 1);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA secure_delete=ON")
            with db:
                yield db
        finally:
            db.close()

    def private(self, text):
        return bool(SECRET.search(text) or any(value in text for value in self.protected))

    def save(self, text, reply, conversation):
        if not self.enabled or self.private(text) or self.private(reply):
            return
        sources = [{"title": s.title, "url": s.url} for s in getattr(reply, "sources", ())
                   if not self.private(s.url) and not self.private(s.title)]
        provenance = "unverified_assistant"
        if sources:
            provenance = "external_sources"
        elif isinstance(reply, DeviceReply):
            provenance = "device_output"
        with self.connection() as db:
            db.execute("INSERT INTO exchanges (conversation,user_text,answer,provenance,sources) VALUES (?,?,?,?,?)",
                       (conversation, text, str(reply), provenance,
                        json.dumps(sources)))

    def conversation(self):
        with self.connection() as db:
            return db.execute("SELECT value FROM settings WHERE name='conversation'").fetchone()[0]

    def recent(self, conversation, limit=10):
        if not self.enabled:
            return []
        with self.connection() as db:
            rows = db.execute("SELECT user_text,answer,provenance,sources FROM exchanges WHERE conversation=? "
                              "ORDER BY id DESC LIMIT ?", (conversation, limit)).fetchall()
        return list(reversed(rows))

    def review_history(self):
        with self.connection() as db:
            rows = db.execute("SELECT user_text, answer FROM exchanges ORDER BY id DESC LIMIT 5").fetchall()
        return "\n".join(f"You: {text[:200]}\nSILAS: {answer[:240]}" for text, answer in reversed(rows))

    def new_conversation(self):
        with self.connection() as db:
            return db.execute("UPDATE settings SET value=value+1 WHERE name='conversation' RETURNING value").fetchone()[0]

    def notes(self, query="", limit=10):
        if not self.enabled:
            return []
        terms = set(re.findall(r"\b\w{3,}\b", query.casefold())) - {
            "silas", "about", "please", "recall", "what", "that", "the", "and", "you", "for", "remember"}
        with self.connection() as db:
            rows = db.execute("SELECT id,category,content FROM notes ORDER BY id DESC").fetchall()
        if query:
            rows = sorted(rows, key=lambda row: len(terms.intersection(
                re.findall(r"\b\w{3,}\b", row[2].casefold()))), reverse=True)
            rows = [row for row in rows if terms.intersection(re.findall(r"\b\w{3,}\b", row[2].casefold()))]
        return rows[:limit]

    def delete(self, target):
        with self.connection() as db:
            if target in ("history", "all memory"):
                db.execute("DELETE FROM exchanges")
            if target == "all memory":
                db.execute("DELETE FROM notes")
            if target.isdecimal() and len(target) <= 18:
                return bool(db.execute("DELETE FROM notes WHERE id=?", (int(target),)).rowcount)
        return target in ("history", "all memory")

    def command(self, text, allow_delete=False):
        clean = text.strip().rstrip(".!?")
        lower = clean.casefold()
        if lower == "memory settings":
            state = "on" if self.enabled else "off"
            return (f"Persistent memory is {state}. Set SILAS_MEMORY in your settings to change it. "
                    "Use Review memory, Review history, Forget followed by a memory number, Delete history, or Delete all memory.")
        deletion = re.fullmatch(r"forget (\d{1,18})|delete (history|all memory)", lower)
        if deletion:
            if not allow_delete:
                return "Confirm the deletion in the desktop window to continue."
            return "Deleted." if self.delete(deletion[1] or deletion[2]) else "That memory number was not found."
        if lower == "review history":
            if not self.enabled:
                return "Persistent memory is disabled."
            return self.review_history() or "There are no saved exchanges."
        remember = re.fullmatch(r"remember (?:that )?(?:(preference|project|correction):\s*)?(.+)", clean, re.I)
        recall = lower == "review memory" or lower == "recall" or lower.startswith("recall ")
        if not remember and not recall:
            return None
        if not self.enabled:
            return "Persistent memory is disabled."
        if remember:
            content = remember[2].strip()
            if not content or self.private(content) or len(content) > 500:
                return "Please use a short memory and leave out credentials and private contact information."
            with self.connection() as db:
                db.execute("INSERT OR IGNORE INTO notes (category,content) VALUES (?,?)",
                           ((remember[1] or "fact").lower(), content))
            return "I’ll remember that."
        query = clean[7:] if lower.startswith("recall ") else ""
        rows = self.notes(query)
        return "\n".join(f"{number}. {category.title()} — {content}" for number, category, content in rows) or "I found no matching memories."
