"""Shared-context ledger: append-only context entries over the mesh store.

The ledger extends the durable local message store in ``aperio.mesh`` so
that several agents working on one task do not lose context between them.
It lives in the *same* SQLite file as the mesh
(``project.state / "mesh" / "messages.sqlite3"``) but in *new* tables, so
existing mesh databases need no migration and the ``messages`` table is
left untouched. It is not a second mailbox, not a transport, and not a
network service: entries are local, deterministic, and stdlib-only, and
stored content is never executed.

An entry is append-only context for one task: a fact, decision, plan,
evidence reference, question, or note, with a sender and a recipient
that are labels only. Corrections are new entries that supersede an
earlier one; nothing is ever edited or deleted. An optional client
``entry_key`` makes an append idempotent for one task.

The versioned context digest is a SHA-256 over a canonical JSON payload
containing the digest version, the task id, and every entry for the task
in id order, following the digest convention in ``aperio.mediator`` and
``aperio.store``. The digest covers append-only content only: it changes
on every new (non-duplicate) append and does not change on ack, read, or
snapshot generation.

Acknowledgement is receipt only, per actor: it records that a labelled
actor saw an entry. It proves nothing about identity or handling, it
never mutates the entry, and it never changes the digest. Nothing in
this module blocks work on unacked entries.

A snapshot is one JSON-serialisable dict a new agent can load without
chat history. It always describes the whole task (digest, entry count,
and last sequence number), even when the returned entries are one page.
If the digest changes while a consumer pages through a snapshot, the
consumer restarts from the beginning.

Constructing a store runs ``CREATE TABLE IF NOT EXISTS``, the same as
``MeshStore`` construction; snapshot generation itself writes nothing
else. Entries and acks carry no signature: anyone with write access to
the local SQLite file can forge them, so no authenticity claim is made.
Concurrent writers rely on SQLite's default locking, as with the mesh.

Deferred, intentionally not in this chunk: no CLI command and no
blocking gate are wired up here. A future chunk may add a read-only CLI
command and, only with explicit owner approval, a gate. Until then, call
:class:`LedgerStore` from code and treat acknowledgement as advisory.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from .model import utc_now
from .store import Project

DIGEST_VERSION = 1
SNAPSHOT_SCHEMA = 1
MAX_BODY_CHARS = 100_000
MAX_ID_CHARS = 128
ENTRY_KINDS = {"fact", "decision", "plan", "evidence", "question", "note"}

LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    supersedes_id INTEGER REFERENCES ledger_entries(id),
    entry_key TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ledger_entry_key
    ON ledger_entries(task_id, entry_key) WHERE entry_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ledger_entries_task ON ledger_entries(task_id, id);
CREATE TABLE IF NOT EXISTS ledger_acks (
    entry_id INTEGER NOT NULL REFERENCES ledger_entries(id),
    actor TEXT NOT NULL,
    ack_at TEXT NOT NULL,
    PRIMARY KEY (entry_id, actor)
);
"""


class LedgerError(RuntimeError):
    """The ledger is invalid or the operation is not allowed."""


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _clean_label(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(f"{field} is required")
    cleaned = value.strip()
    if len(cleaned) > MAX_ID_CHARS:
        raise LedgerError(f"{field} must be at most {MAX_ID_CHARS} characters")
    return cleaned


def compute_digest(task_id: str, entries: list[dict[str, Any]]) -> str:
    """Return the versioned context digest for one task's entries.

    Pure function over entry dicts, so the digest can be asserted
    without a database. ``entries`` must be in id order; only the
    append-only fields take part in the digest.
    """
    payload = {
        "digest_version": DIGEST_VERSION,
        "task_id": task_id,
        "entries": [
            [
                entry["id"],
                entry["thread_id"],
                entry["sender"],
                entry["recipient"],
                entry["kind"],
                entry["body"],
                entry["created_at"],
                entry["supersedes_id"],
            ]
            for entry in entries
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class LedgerStore:
    def __init__(self, project: Project):
        self.project = project
        self.path = project.state / "mesh" / "messages.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(LEDGER_SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def append(
        self,
        sender: str,
        recipient: str,
        body: str,
        *,
        task_id: str,
        kind: str = "note",
        thread_id: str | None = None,
        supersedes_id: int | None = None,
        entry_key: str | None = None,
    ) -> dict[str, Any]:
        sender = _clean_label(sender, "sender")
        recipient = _clean_label(recipient, "recipient")
        task = _clean_label(task_id, "task_id")
        if kind not in ENTRY_KINDS:
            raise LedgerError(f"unsupported entry kind: {kind}")
        if not isinstance(body, str) or not body.strip():
            raise LedgerError("entry body must not be empty")
        if len(body) > MAX_BODY_CHARS:
            raise LedgerError("entry body is too large")
        cleaned_body = body.strip()
        thread = _clean_label(thread_id, "thread_id") if thread_id is not None else task
        if supersedes_id is not None:
            if isinstance(supersedes_id, bool) or not isinstance(supersedes_id, int):
                raise LedgerError("supersedes_id must be an entry id")
            target = self.connection.execute(
                "SELECT id, task_id FROM ledger_entries WHERE id = ?",
                (supersedes_id,),
            ).fetchone()
            if target is None or target["task_id"] != task:
                raise LedgerError(f"unknown superseded entry: {supersedes_id}")
        key: str | None = None
        if entry_key is not None:
            key = _clean_label(entry_key, "entry_key")
            existing = self.connection.execute(
                "SELECT id FROM ledger_entries WHERE task_id = ? AND entry_key = ?",
                (task, key),
            ).fetchone()
            if existing is not None:
                return self.get(existing["id"])
        try:
            cursor = self.connection.execute(
                "INSERT INTO ledger_entries"
                "(task_id, thread_id, sender, recipient, kind, body, created_at,"
                " supersedes_id, entry_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task,
                    thread,
                    sender,
                    recipient,
                    kind,
                    cleaned_body,
                    utc_now(),
                    supersedes_id,
                    key,
                ),
            )
        except sqlite3.IntegrityError:
            # A concurrent append with the same key won the race; the
            # existing entry is the idempotent result.
            self.connection.rollback()
            if key is not None:
                existing = self.connection.execute(
                    "SELECT id FROM ledger_entries WHERE task_id = ? AND entry_key = ?",
                    (task, key),
                ).fetchone()
                if existing is not None:
                    return self.get(existing["id"])
            raise
        self.connection.commit()
        return self.get(cursor.lastrowid)

    def get(self, entry_id: int) -> dict[str, Any]:
        if isinstance(entry_id, bool) or not isinstance(entry_id, int):
            raise LedgerError(f"unknown ledger entry: {entry_id}")
        row = self.connection.execute(
            "SELECT * FROM ledger_entries WHERE id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            raise LedgerError(f"unknown ledger entry: {entry_id}")
        return _row(row)

    def entries(
        self, task_id: str, *, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        task = _clean_label(task_id, "task_id")
        if isinstance(since_id, bool) or not isinstance(since_id, int):
            raise LedgerError("since_id must be an entry id")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise LedgerError("limit must be an integer")
        rows = self.connection.execute(
            "SELECT * FROM ledger_entries WHERE task_id = ? AND id > ?"
            " ORDER BY id LIMIT ?",
            (task, max(0, since_id), max(1, min(limit, 500))),
        ).fetchall()
        return [_row(row) for row in rows]

    def _all_entries(self, task: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM ledger_entries WHERE task_id = ? ORDER BY id",
            (task,),
        ).fetchall()
        return [_row(row) for row in rows]

    def digest(self, task_id: str) -> dict[str, Any]:
        task = _clean_label(task_id, "task_id")
        all_entries = self._all_entries(task)
        return {
            "task_id": task,
            "digest_version": DIGEST_VERSION,
            "digest": compute_digest(task, all_entries),
            "entry_count": len(all_entries),
            "last_seq": all_entries[-1]["id"] if all_entries else 0,
        }

    def ack(self, entry_id: int, actor: str) -> dict[str, Any]:
        if not isinstance(actor, str) or not actor.strip():
            raise LedgerError("acknowledging requires an actor")
        self.get(entry_id)
        now = utc_now()
        self.connection.execute(
            "INSERT OR IGNORE INTO ledger_acks(entry_id, actor, ack_at)"
            " VALUES (?, ?, ?)",
            (entry_id, actor.strip(), now),
        )
        self.connection.commit()
        row = self.connection.execute(
            "SELECT entry_id, actor, ack_at FROM ledger_acks"
            " WHERE entry_id = ? AND actor = ?",
            (entry_id, actor.strip()),
        ).fetchone()
        return _row(row)

    def _acks_by_entry(self, entry_ids: list[int]) -> dict[int, list[str]]:
        if not entry_ids:
            return {}
        placeholders = ", ".join("?" for _ in entry_ids)
        rows = self.connection.execute(
            f"SELECT entry_id, actor FROM ledger_acks"
            f" WHERE entry_id IN ({placeholders}) ORDER BY actor",
            entry_ids,
        ).fetchall()
        grouped: dict[int, list[str]] = {entry_id: [] for entry_id in entry_ids}
        for row in rows:
            grouped[row["entry_id"]].append(row["actor"])
        return grouped

    def snapshot(
        self, task_id: str, *, since_id: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        task = _clean_label(task_id, "task_id")
        all_entries = self._all_entries(task)
        whole_digest = compute_digest(task, all_entries)
        last_seq = all_entries[-1]["id"] if all_entries else 0
        if isinstance(since_id, bool) or not isinstance(since_id, int):
            raise LedgerError("since_id must be an entry id")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise LedgerError("limit must be an integer")
        page = [entry for entry in all_entries if entry["id"] > max(0, since_id)][
            : max(1, min(limit, 500))
        ]
        acks = self._acks_by_entry([entry["id"] for entry in all_entries])
        page_entries = [
            {**entry, "acks": acks.get(entry["id"], [])} for entry in page
        ]
        unacked = [
            entry["id"]
            for entry in all_entries
            if entry["recipient"] not in acks.get(entry["id"], [])
        ]
        complete = not page or page[-1]["id"] == last_seq
        return {
            "schema": SNAPSHOT_SCHEMA,
            "digest_version": DIGEST_VERSION,
            "task_id": task,
            "generated_at": utc_now(),
            "digest": whole_digest,
            "entry_count": len(all_entries),
            "last_seq": last_seq,
            "entries": page_entries,
            "unacked": unacked,
            "complete": complete,
        }
