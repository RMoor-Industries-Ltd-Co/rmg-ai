"""Persistent state: SQLite (WAL). Idempotent registration, retry bookkeeping, a lease for
single-flight workers, scan cursors, and an append-only event log."""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL, source_id TEXT NOT NULL, rev TEXT NOT NULL,
  path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER,
  dropbox_hash TEXT, sha256 TEXT, mime TEXT,
  client_modified TEXT, server_modified TEXT, media_json TEXT,
  status TEXT NOT NULL DEFAULT 'registered',
  category TEXT, rule_id TEXT, planned_dest TEXT, review_required INTEGER,
  duplicate_of INTEGER, source_deleted INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0, next_retry_at REAL, last_error TEXT,
  first_seen REAL NOT NULL, last_seen REAL NOT NULL, handed_off_at REAL,
  UNIQUE (source, source_id, rev)
);
CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_assets_hash ON assets(dropbox_hash);
CREATE TABLE IF NOT EXISTS cursors (
  source TEXT NOT NULL, root TEXT NOT NULL, cursor TEXT NOT NULL, updated_at REAL NOT NULL,
  PRIMARY KEY (source, root)
);
CREATE TABLE IF NOT EXISTS lease (
  name TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, asset_id INTEGER, kind TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at REAL NOT NULL, finished_at REAL, summary TEXT
);
"""

# Terminal-for-the-worker statuses. NOTHING here ever deletes an asset or its source.
PENDING = ("registered", "failed")
STATUS_DONE = "handed_off"


@dataclass
class Entry:
    """One file as reported by a source. Immutable facts about a specific revision."""
    source: str
    source_id: str
    rev: str
    path: str
    name: str
    size: int
    content_hash: str
    client_modified: str = ""
    server_modified: str = ""
    media: dict = field(default_factory=dict)


class Store:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._init()

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)  # explicit transactions
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def _init(self) -> None:
        # executescript commits implicitly, so it gets its own connection. Switching to WAL needs an
        # exclusive lock and SQLite will not always wait for it, so it is done once, here, with a
        # bounded retry — several workers starting at the same instant must not crash each other.
        last: Exception | None = None
        for _ in range(100):
            c = self._connect()
            try:
                c.execute("PRAGMA journal_mode=WAL")
                c.executescript(SCHEMA)
                return
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) and "busy" not in str(e):
                    raise
                last = e
                time.sleep(0.05)
            finally:
                c.close()
        raise last  # type: ignore[misc]

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        c = self._connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()

    # ── events ────────────────────────────────────────────────────────────────────────────
    def event(self, kind: str, asset_id: Optional[int] = None, detail: str = "") -> None:
        with self.tx() as c:
            c.execute("INSERT INTO events(ts, asset_id, kind, detail) VALUES (?,?,?,?)", (time.time(), asset_id, kind, detail[:500]))

    # ── registration (idempotent) ─────────────────────────────────────────────────────────
    def register(self, e: Entry, now: Optional[float] = None) -> tuple[int, bool]:
        """Register one revision of one source file. Returns (asset_id, created). Re-registering
        the same (source, source_id, rev) only refreshes last_seen — it never resets progress."""
        import json

        now = time.time() if now is None else now
        with self.tx() as c:
            row = c.execute("SELECT id FROM assets WHERE source=? AND source_id=? AND rev=?", (e.source, e.source_id, e.rev)).fetchone()
            if row:
                c.execute("UPDATE assets SET last_seen=? WHERE id=?", (now, row["id"]))
                return int(row["id"]), False
            dup = c.execute("SELECT id FROM assets WHERE dropbox_hash=? AND dropbox_hash<>'' ORDER BY id LIMIT 1", (e.content_hash,)).fetchone()
            cur = c.execute(
                "INSERT INTO assets(source, source_id, rev, path, name, size, dropbox_hash, client_modified, server_modified,"
                " media_json, duplicate_of, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e.source, e.source_id, e.rev, e.path, e.name, e.size, e.content_hash, e.client_modified, e.server_modified,
                 json.dumps(e.media or {}, sort_keys=True), dup["id"] if dup else None, now, now),
            )
            aid = int(cur.lastrowid)
            c.execute("INSERT INTO events(ts, asset_id, kind, detail) VALUES (?,?,?,?)",
                      (now, aid, "registered", f"{e.path} rev={e.rev}" + (f" duplicate_of={dup['id']}" if dup else "")))
            return aid, True

    def mark_source_deleted(self, source: str, source_id: str) -> int:
        """Record that the SOURCE no longer lists a file. We keep everything; we delete nothing."""
        with self.tx() as c:
            n = c.execute("UPDATE assets SET source_deleted=1 WHERE source=? AND source_id=?", (source, source_id)).rowcount
            if n:
                c.execute("INSERT INTO events(ts, kind, detail) VALUES (?,?,?)", (time.time(), "source_deleted", source_id[:100]))
            return n

    def mark_deleted_by_path(self, source: str, path_lower: str) -> int:
        """Dropbox reports deletions by path. Mark matching rows; keep every record and every byte."""
        with self.tx() as c:
            n = c.execute("UPDATE assets SET source_deleted=1 WHERE source=? AND lower(path)=?", (source, path_lower.lower())).rowcount
            if n:
                c.execute("INSERT INTO events(ts, kind, detail) VALUES (?,?,?)", (time.time(), "source_deleted", path_lower[:200]))
            return n

    # ── work selection and results ────────────────────────────────────────────────────────
    def due(self, limit: int, now: Optional[float] = None) -> list[sqlite3.Row]:
        now = time.time() if now is None else now
        with self.tx() as c:
            return c.execute(
                "SELECT * FROM assets WHERE (status='registered' OR (status='failed' AND next_retry_at<=?)) AND source_deleted=0"
                " ORDER BY id LIMIT ?", (now, limit)).fetchall()

    def get(self, asset_id: int) -> Optional[sqlite3.Row]:
        with self.tx() as c:
            return c.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()

    def update(self, asset_id: int, **fields: Any) -> None:
        allowed = {"status", "sha256", "mime", "category", "rule_id", "planned_dest", "review_required", "handed_off_at", "attempts", "next_retry_at", "last_error"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"not updatable: {sorted(bad)}")
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE assets SET {sets} WHERE id=?", (*fields.values(), asset_id))

    def fail(self, asset_id: int, error: str, *, max_attempts: int, base: int, cap: int, now: Optional[float] = None) -> str:
        """Record a failure with exponential backoff. After max_attempts the asset is parked as
        'dead' for a human — never retried forever, never deleted."""
        import random

        now = time.time() if now is None else now
        with self.tx() as c:
            row = c.execute("SELECT attempts FROM assets WHERE id=?", (asset_id,)).fetchone()
            attempts = int(row["attempts"]) + 1
            if attempts >= max_attempts:
                status, nxt = "dead", None
            else:
                status, nxt = "failed", now + min(cap, base * (2 ** (attempts - 1))) * (1 + random.random() * 0.1)
            c.execute("UPDATE assets SET status=?, attempts=?, next_retry_at=?, last_error=? WHERE id=?", (status, attempts, nxt, error[:300], asset_id))
            c.execute("INSERT INTO events(ts, asset_id, kind, detail) VALUES (?,?,?,?)", (now, asset_id, status, error[:300]))
            return status

    # ── cursors ───────────────────────────────────────────────────────────────────────────
    def get_cursor(self, source: str, root: str) -> Optional[str]:
        with self.tx() as c:
            r = c.execute("SELECT cursor FROM cursors WHERE source=? AND root=?", (source, root)).fetchone()
            return r["cursor"] if r else None

    def set_cursor(self, source: str, root: str, cursor: str) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO cursors(source, root, cursor, updated_at) VALUES (?,?,?,?) ON CONFLICT(source, root) DO UPDATE SET cursor=excluded.cursor, updated_at=excluded.updated_at",
                      (source, root, cursor, time.time()))

    def clear_cursor(self, source: str, root: str) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM cursors WHERE source=? AND root=?", (source, root))

    # ── lease: one worker at a time ───────────────────────────────────────────────────────
    def acquire_lease(self, name: str, owner: str, ttl: float, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        with self.tx() as c:
            r = c.execute("SELECT owner, expires_at FROM lease WHERE name=?", (name,)).fetchone()
            if r and r["owner"] != owner and r["expires_at"] > now:
                return False
            c.execute("INSERT INTO lease(name, owner, expires_at) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET owner=excluded.owner, expires_at=excluded.expires_at",
                      (name, owner, now + ttl))
            return True

    def renew_lease(self, name: str, owner: str, ttl: float, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        with self.tx() as c:
            n = c.execute("UPDATE lease SET expires_at=? WHERE name=? AND owner=?", (now + ttl, name, owner)).rowcount
            return n == 1

    def release_lease(self, name: str, owner: str) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM lease WHERE name=? AND owner=?", (name, owner))

    # ── reporting ─────────────────────────────────────────────────────────────────────────
    def counts(self) -> dict[str, int]:
        with self.tx() as c:
            return {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM assets GROUP BY status")}
