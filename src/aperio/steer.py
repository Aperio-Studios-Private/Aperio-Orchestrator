"""Live-steer prototype: an append-only event journal plus a poll/reply
state machine, with cleanup by session close.

A steer is one plain-words instruction from a labelled actor about one
task. The prototype records steers, lets a handler claim and reply to
them, and lets a labelled actor resolve them. It does not apply, bake,
or persist anything into a target project, it does not edit files, run
commands, serve HTTP, inject script, or talk to a browser or a dev
server, and it does not decide what good design is. Turning an accepted
steer into real work stays a normal Aperio plan, approved with the exact
approval phrase through the existing loop.

Storage is one append-only JSONL journal per project,
``project.state / "steer.jsonl"``. State is derived, never stored
separately: every read replays the journal from line one, so a crash
loses nothing that was appended and a restart replays to the same
state. Rows are never edited, deleted, truncated, or compacted in this
chunk, including for closed sessions. The journal is project state
under ``.aperio/`` and is never committed.

Journal rows carry no signature: anyone with write access to the local
``.aperio/`` directory can forge or rewrite history, so no authenticity
claim is made. Stored content is never executed. Mutating methods run
their read-modify-append inside ``Project.lock()``, which is
best-effort only (see ``aperio.store``); concurrent writers on one
machine may still race, and no cross-host claim is made.

Deferred, intentionally not in this chunk: no CLI command, no MCP
tool, no dashboard change, no helper server, no browser overlay, and
no blocking gate are wired up here. A future overlay chunk owns
transport only and must call these methods; it must never write
journal rows itself. Until then, call :class:`SteerStore` from code
and treat a resolution as a recorded decision, not an applied change.
"""

from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

from .model import new_id, utc_now
from .store import Project

STEER_SCHEMA = 1
MAX_PAYLOAD_CHARS = 100_000
MAX_MESSAGE_CHARS = 100_000
MAX_ID_CHARS = 128

ROW_TYPES = {
    "session.opened",
    "steer.recorded",
    "steer.claimed",
    "steer.replied",
    "steer.resolved",
    "session.closed",
}
ITEM_KINDS = {"steer"}
OUTCOMES = {"done", "error"}
DECISIONS = {"accept", "discard"}
ITEM_STATES = ("open", "claimed", "replied", "resolved")


class SteerError(RuntimeError):
    """The steer journal is invalid or the operation is not allowed."""


def _clean_label(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SteerError(f"{field} is required")
    cleaned = value.strip()
    if len(cleaned) > MAX_ID_CHARS:
        raise SteerError(f"{field} must be at most {MAX_ID_CHARS} characters")
    return cleaned


def _clean_optional_key(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _clean_label(value, field)


def _validate_json_value(value: Any, field: str) -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SteerError(f"{field} values must be finite numbers")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item, field)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise SteerError(f"{field} keys must be strings")
            _validate_json_value(item, field)
        return
    raise SteerError(f"{field} values must be JSON-serialisable")


def _validate_target(target: Any) -> dict[str, Any]:
    if not isinstance(target, dict):
        raise SteerError("steer target must be an object")
    _validate_json_value(target, "target")
    return target


def _validate_message(message: Any) -> str:
    if not isinstance(message, str) or not message.strip():
        raise SteerError("steer message must not be empty")
    cleaned = message.strip()
    if len(cleaned) > MAX_MESSAGE_CHARS:
        raise SteerError("steer message is too large")
    return cleaned


def _validate_note(note: Any) -> str:
    if not isinstance(note, str):
        raise SteerError("note must be a string")
    if len(note) > MAX_MESSAGE_CHARS:
        raise SteerError("note is too large")
    return note


def _validate_files(files: Any) -> list[str]:
    if not isinstance(files, list):
        raise SteerError("files must be a list of project-relative paths")
    cleaned: list[str] = []
    for value in files:
        if not isinstance(value, str) or not value.strip():
            raise SteerError("files must be non-empty project-relative paths")
        path = value.strip()
        if path in {".", ".."}:
            raise SteerError(f"file path must stay inside the project: {path}")
        if path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", path):
            raise SteerError(f"file path must stay inside the project: {path}")
        if ".." in path.replace("\\", "/").split("/"):
            raise SteerError(f"file path must stay inside the project: {path}")
        cleaned.append(path)
    return cleaned


def _check_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise SteerError("journal payload must be an object")
    try:
        encoded = json.dumps(payload, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise SteerError("journal payload must be JSON-serialisable") from exc
    if len(encoded) > MAX_PAYLOAD_CHARS:
        raise SteerError("journal payload is too large")
    return payload


def _counts(items: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts = {state: 0 for state in ITEM_STATES}
    for item in items.values():
        counts[item["state"]] += 1
    return counts


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "item_id": item["item_id"],
        "session_id": item["session_id"],
        "kind": item["kind"],
        "target": copy.deepcopy(item["target"]),
        "message": item["message"],
        "actor": item["actor"],
        "state": item["state"],
        "seq": item["seq"],
        "at": item["at"],
        "claim_token": item["claim_token"],
        "reply": copy.deepcopy(item["reply"]),
        "resolution": copy.deepcopy(item["resolution"]),
    }


def _public_session(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": session["session_id"],
        "task_id": session["task_id"],
        "label": session["label"],
        "status": session["status"],
        "seq": session["seq"],
        "counts": _counts(session["items"]),
        "items": [_public_item(item) for item in session["items"].values()],
    }


def _public_summary(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": session["session_id"],
        "task_id": session["task_id"],
        "label": session["label"],
        "status": session["status"],
        "seq": session["seq"],
        "counts": _counts(session["items"]),
    }


def _replay_internal(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Replay journal rows into internal derived session state.

    Raises :class:`SteerError` on a bad schema, an unknown row type, a
    row referencing an unknown session or item, a duplicate sequence
    number, or an illegal transition encoded in the rows. A journal is
    only ever written by :class:`SteerStore`, so such a row means
    corruption or hand-editing; replay fails closed, never skips it.
    """
    sessions: dict[str, dict[str, Any]] = {}
    items: dict[str, dict[str, Any]] = {}
    expected_seq = 0
    for row in rows:
        if not isinstance(row, dict):
            raise SteerError("journal row must be an object")
        if row.get("schema") != STEER_SCHEMA:
            raise SteerError(f"unsupported steer schema: {row.get('schema')!r}")
        seq = row.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise SteerError("journal row seq must be an integer")
        expected_seq += 1
        if seq != expected_seq:
            raise SteerError(f"journal seq out of order: {seq}")
        row_type = row.get("type")
        if row_type not in ROW_TYPES:
            raise SteerError(f"unknown journal row type: {row_type!r}")
        session_id = row.get("session_id")
        if (
            not isinstance(session_id, str)
            or not session_id.strip()
            or len(session_id.strip()) > MAX_ID_CHARS
        ):
            raise SteerError("journal row session_id is invalid")
        session_id = session_id.strip()
        actor = row.get("actor")
        if (
            not isinstance(actor, str)
            or not actor.strip()
            or len(actor.strip()) > MAX_ID_CHARS
        ):
            raise SteerError("journal row actor is invalid")
        actor = actor.strip()
        at = row.get("at")
        if not isinstance(at, str) or not at:
            raise SteerError("journal row at is invalid")
        payload = _check_payload(row.get("payload"))
        item_id = row.get("item_id")
        if row_type in {"session.opened", "session.closed"}:
            if item_id is not None:
                raise SteerError("session row must not carry an item id")
        else:
            if (
                not isinstance(item_id, str)
                or not item_id.strip()
                or len(item_id.strip()) > MAX_ID_CHARS
            ):
                raise SteerError("journal row item_id is invalid")
            item_id = item_id.strip()

        if row_type == "session.opened":
            if session_id in sessions:
                raise SteerError(f"duplicate session: {session_id}")
            task_id = payload.get("task_id")
            if task_id is not None:
                if (
                    not isinstance(task_id, str)
                    or not task_id.strip()
                    or len(task_id.strip()) > MAX_ID_CHARS
                ):
                    raise SteerError("session task_id is invalid")
                task_id = task_id.strip()
            label = payload.get("label")
            if not isinstance(label, str):
                raise SteerError("session label must be a string")
            sessions[session_id] = {
                "session_id": session_id,
                "task_id": task_id,
                "label": label,
                "status": "open",
                "first_seq": seq,
                "seq": seq,
                "closed_seq": None,
                "closed_at": None,
                "items": {},
            }
            continue

        session = sessions.get(session_id)
        if session is None:
            raise SteerError(f"journal row references unknown session: {session_id}")
        if row_type == "session.closed":
            if session["status"] != "open":
                raise SteerError(f"session is already closed: {session_id}")
            reason = payload.get("reason")
            if not isinstance(reason, str):
                raise SteerError("session close reason must be a string")
            session["status"] = "closed"
            session["seq"] = seq
            session["closed_seq"] = seq
            session["closed_at"] = at
            continue

        if session["status"] != "open":
            raise SteerError(f"session is closed: {session_id}")
        if row_type == "steer.recorded":
            if item_id in items:
                raise SteerError(f"duplicate steer item: {item_id}")
            if payload.get("kind") not in ITEM_KINDS:
                raise SteerError(f"unsupported steer kind: {payload.get('kind')!r}")
            target = _validate_target(payload.get("target"))
            message = _validate_message(payload.get("message"))
            item_key = _clean_optional_key(payload.get("item_key"), "item_key")
            if item_key is not None and any(
                item["_item_key"] == item_key for item in session["items"].values()
            ):
                raise SteerError(f"duplicate item key in session: {item_key}")
            item = {
                "item_id": item_id,
                "session_id": session_id,
                "kind": "steer",
                "target": copy.deepcopy(target),
                "message": message,
                "actor": actor,
                "state": "open",
                "seq": seq,
                "at": at,
                "claim_token": None,
                "reply": None,
                "resolution": None,
                "_item_key": item_key,
                "_last_seq": seq,
                "_claim_actor": None,
                "_claim_seq": None,
                "_claim_at": None,
                "_reply_key": None,
            }
            session["items"][item_id] = item
            items[item_id] = item
            session["seq"] = seq
            continue

        item = items.get(item_id)
        if item is None or item["session_id"] != session_id:
            raise SteerError(f"journal row references unknown item: {item_id}")
        if row_type == "steer.claimed":
            if item["state"] != "open":
                raise SteerError(f"item is not open: {item_id}")
            token = payload.get("claim_token")
            if (
                not isinstance(token, str)
                or not token.strip()
                or len(token.strip()) > MAX_ID_CHARS
            ):
                raise SteerError("claim token is invalid")
            item["state"] = "claimed"
            item["claim_token"] = token.strip()
            item["_claim_actor"] = actor
            item["_claim_seq"] = seq
            item["_claim_at"] = at
            item["_last_seq"] = seq
            session["seq"] = seq
            continue
        if row_type == "steer.replied":
            if item["state"] != "claimed":
                raise SteerError(f"item is not claimed: {item_id}")
            if payload.get("claim_token") != item["claim_token"]:
                raise SteerError("reply claim token does not match the claim")
            outcome = payload.get("outcome")
            if outcome not in OUTCOMES:
                raise SteerError(f"unsupported reply outcome: {outcome!r}")
            note = _validate_note(payload.get("note"))
            files = _validate_files(payload.get("files"))
            reply_key = _clean_optional_key(payload.get("reply_key"), "reply_key")
            item["reply"] = {
                "item_id": item_id,
                "claim_token": item["claim_token"],
                "outcome": outcome,
                "note": note,
                "files": files,
                "seq": seq,
                "at": at,
            }
            item["state"] = "replied"
            item["_reply_key"] = reply_key
            item["_last_seq"] = seq
            session["seq"] = seq
            continue
        # steer.resolved
        if item["state"] != "replied":
            raise SteerError(f"item is not replied: {item_id}")
        decision = payload.get("decision")
        if decision not in DECISIONS:
            raise SteerError(f"unsupported resolution decision: {decision!r}")
        by = _clean_label(payload.get("by"), "by")
        note = _validate_note(payload.get("note"))
        item["resolution"] = {
            "item_id": item_id,
            "decision": decision,
            "by": by,
            "note": note,
            "seq": seq,
            "at": at,
        }
        item["state"] = "resolved"
        item["_last_seq"] = seq
        session["seq"] = seq
    return sessions


def replay(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Replay journal rows into derived session views.

    Pure function over journal rows, so the state machine can be
    asserted without a file. Returns one derived session dict per
    session, keyed by session id. Raises :class:`SteerError` on any
    invalid row or illegal transition.
    """
    return {
        session_id: _public_session(session)
        for session_id, session in _replay_internal(rows).items()
    }


class SteerStore:
    """Append-only steer journal with a claim-token poll/reply machine."""

    def __init__(self, project: Project):
        self.project = project
        self.path = project.state / "steer.jsonl"

    def close(self) -> None:
        """No connection to close; present for symmetry with other stores."""

    def _read_rows(self) -> list[dict[str, Any]]:
        return self.project._read_jsonl(self.path)

    def _append_row(self, row: dict[str, Any]) -> None:
        self.project._append_jsonl(self.path, row)

    def _mutate(self, action: Any) -> Any:
        with self.project.lock():
            rows = self._read_rows()
            state = _replay_internal(rows)
            result, row = action(state, rows)
            if row is not None:
                self._append_row(row)
            return result

    @staticmethod
    def replay(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Replay journal rows; see the module-level :func:`replay`."""
        return replay(rows)

    def open_session(
        self,
        *,
        task_id: str | None = None,
        label: str = "",
        actor: str = "owner",
    ) -> dict[str, Any]:
        actor = _clean_label(actor, "actor")
        if task_id is not None:
            task_id = _clean_label(task_id, "task_id")
        if not isinstance(label, str):
            raise SteerError("session label must be a string")
        label = label.strip()

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            seq = rows[-1]["seq"] + 1 if rows else 1
            session_id = new_id("session")
            at = utc_now()
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "session.opened",
                "session_id": session_id,
                "item_id": None,
                "actor": actor,
                "at": at,
                "payload": {"task_id": task_id, "label": label},
            }
            _check_payload(row["payload"])
            return (
                {
                    "session_id": session_id,
                    "task_id": task_id,
                    "label": label,
                    "status": "open",
                    "seq": seq,
                    "at": at,
                },
                row,
            )

        return self._mutate(action)

    def record(
        self,
        session_id: str,
        *,
        target: dict[str, Any],
        message: str,
        actor: str = "owner",
        item_key: str | None = None,
    ) -> dict[str, Any]:
        session_id = _clean_label(session_id, "session_id")
        actor = _clean_label(actor, "actor")
        target = _validate_target(target)
        message = _validate_message(message)
        item_key = _clean_optional_key(item_key, "item_key")

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            session = state.get(session_id)
            if session is None:
                raise SteerError(f"unknown session: {session_id}")
            if session["status"] != "open":
                raise SteerError(f"session is closed: {session_id}")
            if item_key is not None:
                for item in session["items"].values():
                    if item["_item_key"] == item_key:
                        return _public_item(item), None
            seq = rows[-1]["seq"] + 1 if rows else 1
            item_id = new_id("steer")
            at = utc_now()
            payload = {
                "kind": "steer",
                "target": copy.deepcopy(target),
                "message": message,
                "item_key": item_key,
            }
            _check_payload(payload)
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "steer.recorded",
                "session_id": session_id,
                "item_id": item_id,
                "actor": actor,
                "at": at,
                "payload": payload,
            }
            return (
                {
                    "item_id": item_id,
                    "session_id": session_id,
                    "kind": "steer",
                    "target": copy.deepcopy(target),
                    "message": message,
                    "actor": actor,
                    "state": "open",
                    "seq": seq,
                    "at": at,
                    "claim_token": None,
                    "reply": None,
                    "resolution": None,
                },
                row,
            )

        return self._mutate(action)

    def poll(
        self, session_id: str, *, since_seq: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        """Pure read: returns pending items, appends and mutates nothing."""
        session_id = _clean_label(session_id, "session_id")
        if isinstance(since_seq, bool) or not isinstance(since_seq, int):
            raise SteerError("since_seq must be an integer")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise SteerError("limit must be an integer")
        state = _replay_internal(self._read_rows())
        session = state.get(session_id)
        if session is None:
            raise SteerError(f"unknown session: {session_id}")
        cursor = max(0, since_seq)
        pending = [
            item
            for item in session["items"].values()
            if item["state"] in {"open", "claimed"} and item["_last_seq"] > cursor
        ]
        pending.sort(key=lambda item: item["_last_seq"])
        page = pending[: max(1, min(limit, 500))]
        return {
            "schema": STEER_SCHEMA,
            "session_id": session_id,
            "status": session["status"],
            "seq": session["seq"],
            "items": [_public_item(item) for item in page],
        }

    def claim(self, item_id: str, actor: str) -> dict[str, Any]:
        item_id = _clean_label(item_id, "item_id")
        actor = _clean_label(actor, "actor")

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            item = self._find_item(state, item_id)
            session = state[item["session_id"]]
            if session["status"] != "open":
                raise SteerError(f"session is closed: {item['session_id']}")
            if item["state"] == "claimed":
                if item["_claim_actor"] == actor:
                    return (
                        {
                            "item_id": item_id,
                            "actor": actor,
                            "claim_token": item["claim_token"],
                            "seq": item["_claim_seq"],
                            "at": item["_claim_at"],
                        },
                        None,
                    )
                raise SteerError(f"item is already claimed: {item_id}")
            if item["state"] != "open":
                raise SteerError(f"item is not open: {item_id}")
            seq = rows[-1]["seq"] + 1 if rows else 1
            token = new_id("claim")
            at = utc_now()
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "steer.claimed",
                "session_id": item["session_id"],
                "item_id": item_id,
                "actor": actor,
                "at": at,
                "payload": {"claim_token": token},
            }
            _check_payload(row["payload"])
            return (
                {
                    "item_id": item_id,
                    "actor": actor,
                    "claim_token": token,
                    "seq": seq,
                    "at": at,
                },
                row,
            )

        return self._mutate(action)

    def reply(
        self,
        item_id: str,
        *,
        claim_token: str,
        outcome: str,
        note: str = "",
        files: list[str] | None = None,
        reply_key: str | None = None,
        actor: str = "",
    ) -> dict[str, Any]:
        item_id = _clean_label(item_id, "item_id")
        if not isinstance(claim_token, str) or not claim_token.strip():
            raise SteerError("claim token is required")
        claim_token = claim_token.strip()
        if outcome not in OUTCOMES:
            raise SteerError(f"unsupported reply outcome: {outcome!r}")
        note = _validate_note(note)
        files = _validate_files([] if files is None else files)
        reply_key = _clean_optional_key(reply_key, "reply_key")
        if isinstance(actor, str) and not actor.strip():
            actor = ""
        elif actor:
            actor = _clean_label(actor, "actor")
        else:
            raise SteerError("actor must be a string")

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            item = self._find_item(state, item_id)
            session = state[item["session_id"]]
            if session["status"] != "open":
                raise SteerError(f"session is closed: {item['session_id']}")
            if item["state"] == "replied":
                if claim_token != item["claim_token"]:
                    raise SteerError("reply claim token does not match the claim")
                if reply_key is not None and reply_key == item["_reply_key"]:
                    return copy.deepcopy(item["reply"]), None
                raise SteerError(f"item already has a reply: {item_id}")
            if item["state"] != "claimed":
                raise SteerError(f"item is not claimed: {item_id}")
            if claim_token != item["claim_token"]:
                raise SteerError("reply claim token does not match the claim")
            if actor and actor != item["_claim_actor"]:
                raise SteerError("reply actor does not match the claiming actor")
            seq = rows[-1]["seq"] + 1 if rows else 1
            at = utc_now()
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "steer.replied",
                "session_id": item["session_id"],
                "item_id": item_id,
                "actor": item["_claim_actor"],
                "at": at,
                "payload": {
                    "claim_token": claim_token,
                    "outcome": outcome,
                    "note": note,
                    "files": list(files),
                    "reply_key": reply_key,
                },
            }
            _check_payload(row["payload"])
            return (
                {
                    "item_id": item_id,
                    "claim_token": claim_token,
                    "outcome": outcome,
                    "note": note,
                    "files": list(files),
                    "seq": seq,
                    "at": at,
                },
                row,
            )

        return self._mutate(action)

    def resolve(
        self, item_id: str, *, decision: str, by: str, note: str = ""
    ) -> dict[str, Any]:
        item_id = _clean_label(item_id, "item_id")
        if decision not in DECISIONS:
            raise SteerError(f"unsupported resolution decision: {decision!r}")
        by = _clean_label(by, "by")
        note = _validate_note(note)

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            item = self._find_item(state, item_id)
            session = state[item["session_id"]]
            if session["status"] != "open":
                raise SteerError(f"session is closed: {item['session_id']}")
            if item["state"] != "replied":
                raise SteerError(f"item is not replied: {item_id}")
            seq = rows[-1]["seq"] + 1 if rows else 1
            at = utc_now()
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "steer.resolved",
                "session_id": item["session_id"],
                "item_id": item_id,
                "actor": by,
                "at": at,
                "payload": {"decision": decision, "by": by, "note": note},
            }
            _check_payload(row["payload"])
            return (
                {
                    "item_id": item_id,
                    "decision": decision,
                    "by": by,
                    "note": note,
                    "seq": seq,
                    "at": at,
                },
                row,
            )

        return self._mutate(action)

    def session(self, session_id: str) -> dict[str, Any]:
        session_id = _clean_label(session_id, "session_id")
        state = _replay_internal(self._read_rows())
        session = state.get(session_id)
        if session is None:
            raise SteerError(f"unknown session: {session_id}")
        return _public_session(session)

    def sessions(self) -> list[dict[str, Any]]:
        state = _replay_internal(self._read_rows())
        ordered = sorted(state.values(), key=lambda session: session["first_seq"])
        return [_public_summary(session) for session in ordered]

    def close_session(
        self, session_id: str, *, reason: str = "", actor: str = "owner"
    ) -> dict[str, Any]:
        session_id = _clean_label(session_id, "session_id")
        actor = _clean_label(actor, "actor")
        if not isinstance(reason, str):
            raise SteerError("session close reason must be a string")

        def action(state: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
            session = state.get(session_id)
            if session is None:
                raise SteerError(f"unknown session: {session_id}")
            if session["status"] == "closed":
                return (
                    {
                        "session_id": session_id,
                        "status": "closed",
                        "seq": session["closed_seq"],
                        "at": session["closed_at"],
                    },
                    None,
                )
            seq = rows[-1]["seq"] + 1 if rows else 1
            at = utc_now()
            row = {
                "seq": seq,
                "schema": STEER_SCHEMA,
                "type": "session.closed",
                "session_id": session_id,
                "item_id": None,
                "actor": actor,
                "at": at,
                "payload": {"reason": reason},
            }
            _check_payload(row["payload"])
            return (
                {"session_id": session_id, "status": "closed", "seq": seq, "at": at},
                row,
            )

        return self._mutate(action)

    @staticmethod
    def _find_item(
        state: dict[str, dict[str, Any]], item_id: str
    ) -> dict[str, Any]:
        for session in state.values():
            item = session["items"].get(item_id)
            if item is not None:
                return item
        raise SteerError(f"unknown steer item: {item_id}")
