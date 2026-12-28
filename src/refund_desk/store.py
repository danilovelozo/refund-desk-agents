"""SQLite: the current state of each run, an append-only event log, approvals and refunds."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    version INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    run_id TEXT NOT NULL,
    proposal_hash TEXT NOT NULL,
    approver TEXT NOT NULL,
    PRIMARY KEY (run_id, proposal_hash, approver)
);
CREATE TABLE IF NOT EXISTS refunds (
    run_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
"""


class Outdated(Exception):
    """Someone else moved the run on since it was loaded. The caller's result is dropped."""


@dataclass
class Run:
    run_id: str
    state: str
    version: int
    data: dict


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        # isolation_level=None: transactions are opened only by `transaction()` below.
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Take the write lock first, so what is read inside cannot change before the commit."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def create(self, run_id: str, state: str, data: dict) -> None:
        self.db.execute(
            "INSERT INTO runs VALUES (?, ?, 1, ?)",
            (run_id, state, json.dumps(data, ensure_ascii=False)),
        )

    def load(self, run_id: str) -> Run | None:
        row = self.db.execute(
            "SELECT state, version, data FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return Run(run_id, row[0], row[1], json.loads(row[2])) if row else None

    def save(self, run: Run, state: str) -> None:
        """Move the run on, only if nobody else did since it was loaded.

        A model call takes seconds. In that time a person may have rejected the case, or another
        process may have resumed it, and an old result must not bring it back.
        """
        done = self.db.execute(
            "UPDATE runs SET state = ?, version = version + 1, data = ? "
            "WHERE run_id = ? AND version = ?",
            (state, json.dumps(run.data, ensure_ascii=False), run.run_id, run.version),
        )
        if done.rowcount == 0:
            raise Outdated(run.run_id)
        run.state, run.version = state, run.version + 1

    def runs(self) -> list[tuple[str, str]]:
        return self.db.execute("SELECT run_id, state FROM runs ORDER BY run_id").fetchall()

    def log(self, run_id: str, kind: str, data: dict) -> None:
        self.db.execute(
            "INSERT INTO events (run_id, at, kind, data) VALUES (?, ?, ?, ?)",
            (
                run_id,
                datetime.now(UTC).isoformat(timespec="seconds"),
                kind,
                json.dumps(data, ensure_ascii=False, default=str),
            ),
        )

    def events(self, run_id: str) -> list[tuple[str, str, dict]]:
        rows = self.db.execute(
            "SELECT at, kind, data FROM events WHERE run_id = ? ORDER BY event_id", (run_id,)
        )
        return [(at, kind, json.loads(data)) for at, kind, data in rows]

    def add_approval(self, run_id: str, proposal_hash: str, approver: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO approvals VALUES (?, ?, ?)", (run_id, proposal_hash, approver)
        )

    def approvers(self, run_id: str, proposal_hash: str) -> list[str]:
        rows = self.db.execute(
            "SELECT approver FROM approvals WHERE run_id = ? AND proposal_hash = ? "
            "ORDER BY approver",
            (run_id, proposal_hash),
        )
        return [row[0] for row in rows]

    def add_refund(self, run_id: str, order_id: str, refund: dict) -> None:
        """One refund per run: the primary key refuses a second one (AC-09)."""
        self.db.execute(
            "INSERT INTO refunds VALUES (?, ?, ?)", (run_id, order_id, json.dumps(refund))
        )

    def refunds_of(self, order_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT data FROM refunds WHERE order_id = ? ORDER BY rowid", (order_id,)
        )
        return [json.loads(row[0]) for row in rows]
