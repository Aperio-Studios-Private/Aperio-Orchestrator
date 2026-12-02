from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from aperio.steer import STEER_SCHEMA, SteerError, SteerStore, replay
from aperio.store import Project


class SteerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="aperio-steer-")
        self.root = Path(self.temp.name)
        self.project = Project.init(self.root, name="steer-test")
        self.store = SteerStore(self.project)

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def _journal_lines(self) -> list[str]:
        path = self.project.state / "steer.jsonl"
        if not path.is_file():
            return []
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_open_record_and_poll_defaults(self) -> None:
        opened = self.store.open_session(task_id="task-a", label="live")
        self.assertTrue(opened["session_id"].startswith("session-"))
        self.assertEqual(opened["task_id"], "task-a")
        self.assertEqual(opened["label"], "live")
        self.assertEqual(opened["status"], "open")
        item = self.store.record(
            opened["session_id"],
            target={"selector": "#hero"},
            message="Make it bigger",
        )
        self.assertTrue(item["item_id"].startswith("steer-"))
        self.assertEqual(item["session_id"], opened["session_id"])
        self.assertEqual(item["kind"], "steer")
        self.assertEqual(item["target"], {"selector": "#hero"})
        self.assertEqual(item["message"], "Make it bigger")
        self.assertEqual(item["actor"], "owner")
        self.assertEqual(item["state"], "open")
        self.assertIsNone(item["claim_token"])
        self.assertIsNone(item["reply"])
        self.assertIsNone(item["resolution"])
        polled = self.store.poll(opened["session_id"])
        self.assertEqual(polled["schema"], STEER_SCHEMA)
        self.assertEqual(polled["status"], "open")
        self.assertEqual(len(polled["items"]), 1)
        self.assertEqual(polled["items"][0]["item_id"], item["item_id"])
        viewed = self.store.session(opened["session_id"])
        self.assertEqual(viewed["counts"], {"open": 1, "claimed": 0, "replied": 0, "resolved": 0})
        self.assertEqual(len(viewed["items"]), 1)

    def test_record_validation_refuses_bad_input(self) -> None:
        opened = self.store.open_session()
        with self.assertRaises(SteerError):
            self.store.record("session-0000000000", target={}, message="hi")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={}, message="   ")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={}, message="x" * 100_001)
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target="selector", message="hi")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={"value": {1, 2}}, message="hi")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={1: "x"}, message="hi")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={}, message="hi", actor="   ")
        with self.assertRaises(SteerError):
            self.store.open_session(actor="   ")
        self.assertEqual(len(self._journal_lines()), 1)

    def test_item_key_is_idempotent_per_session(self) -> None:
        first_session = self.store.open_session()
        other_session = self.store.open_session()
        first = self.store.record(
            first_session["session_id"],
            target={},
            message="once",
            item_key="key-1",
        )
        again = self.store.record(
            first_session["session_id"],
            target={},
            message="different body",
            item_key="key-1",
        )
        self.assertEqual(again["item_id"], first["item_id"])
        self.assertEqual(again["message"], "once")
        self.assertEqual(len(self.store.session(first_session["session_id"])["items"]), 1)
        other = self.store.record(
            other_session["session_id"],
            target={},
            message="once",
            item_key="key-1",
        )
        self.assertNotEqual(other["item_id"], first["item_id"])

    def test_claim_is_idempotent_for_same_actor(self) -> None:
        opened = self.store.open_session()
        item = self.store.record(opened["session_id"], target={}, message="fix it")
        claimed = self.store.claim(item["item_id"], "handler")
        self.assertIsNotNone(claimed["claim_token"])
        self.assertEqual(claimed["actor"], "handler")
        again = self.store.claim(item["item_id"], "handler")
        self.assertEqual(again["claim_token"], claimed["claim_token"])
        self.assertEqual(again["seq"], claimed["seq"])
        with self.assertRaises(SteerError):
            self.store.claim(item["item_id"], "someone-else")
        with self.assertRaises(SteerError):
            self.store.claim("steer-0000000000", "handler")
        polled = self.store.poll(opened["session_id"])
        self.assertEqual(polled["items"][0]["state"], "claimed")
        self.assertEqual(polled["items"][0]["claim_token"], claimed["claim_token"])

    def test_reply_requires_token_and_records_outcome_without_writing_files(self) -> None:
        opened = self.store.open_session()
        item = self.store.record(opened["session_id"], target={}, message="fix it")
        claimed = self.store.claim(item["item_id"], "handler")
        before_seq = self.store.session(opened["session_id"])["seq"]
        before_lines = len(self._journal_lines())
        with self.assertRaises(SteerError):
            self.store.reply(item["item_id"], claim_token="claim-wrong", outcome="done")
        self.assertEqual(self.store.session(opened["session_id"])["seq"], before_seq)
        self.assertEqual(len(self._journal_lines()), before_lines)
        replied = self.store.reply(
            item["item_id"],
            claim_token=claimed["claim_token"],
            outcome="done",
            note="done in my workspace",
            files=["new-file.txt"],
            reply_key="reply-1",
        )
        self.assertEqual(replied["outcome"], "done")
        self.assertEqual(replied["files"], ["new-file.txt"])
        self.assertFalse((self.root / "new-file.txt").exists())
        again = self.store.reply(
            item["item_id"],
            claim_token=claimed["claim_token"],
            outcome="error",
            note="different note",
            reply_key="reply-1",
        )
        self.assertEqual(again["outcome"], "done")
        self.assertEqual(again["seq"], replied["seq"])
        with self.assertRaises(SteerError):
            self.store.reply(
                item["item_id"],
                claim_token=claimed["claim_token"],
                outcome="done",
                reply_key="reply-2",
            )
        second = self.store.record(opened["session_id"], target={}, message="second")
        second_claim = self.store.claim(second["item_id"], "handler")
        with self.assertRaises(SteerError):
            self.store.reply(
                second["item_id"],
                claim_token=second_claim["claim_token"],
                outcome="done",
                files=["/tmp/evil.txt"],
            )
        with self.assertRaises(SteerError):
            self.store.reply(
                second["item_id"],
                claim_token=second_claim["claim_token"],
                outcome="done",
                files=["../evil.txt"],
            )
        self.assertEqual(
            self.store.session(opened["session_id"])["items"][1]["state"], "claimed"
        )

    def test_resolve_only_from_replied_and_leaves_poll(self) -> None:
        opened = self.store.open_session()
        open_item = self.store.record(opened["session_id"], target={}, message="open")
        with self.assertRaises(SteerError):
            self.store.resolve(open_item["item_id"], decision="accept", by="owner")
        claimed_item = self.store.record(opened["session_id"], target={}, message="claimed")
        self.store.claim(claimed_item["item_id"], "handler")
        with self.assertRaises(SteerError):
            self.store.resolve(claimed_item["item_id"], decision="accept", by="owner")
        done_item = self.store.record(opened["session_id"], target={}, message="done")
        done_claim = self.store.claim(done_item["item_id"], "handler")
        self.store.reply(done_item["item_id"], claim_token=done_claim["claim_token"], outcome="done")
        bad_item = self.store.record(opened["session_id"], target={}, message="bad")
        bad_claim = self.store.claim(bad_item["item_id"], "handler")
        self.store.reply(bad_item["item_id"], claim_token=bad_claim["claim_token"], outcome="done")
        with self.assertRaises(SteerError):
            self.store.resolve(bad_item["item_id"], decision="maybe", by="owner")
        resolved = self.store.resolve(done_item["item_id"], decision="accept", by="owner")
        self.assertEqual(resolved["decision"], "accept")
        with self.assertRaises(SteerError):
            self.store.resolve(done_item["item_id"], decision="discard", by="owner")
        discarded = self.store.resolve(bad_item["item_id"], decision="discard", by="owner")
        self.assertEqual(discarded["decision"], "discard")
        polled_ids = [entry["item_id"] for entry in self.store.poll(opened["session_id"])["items"]]
        self.assertNotIn(done_item["item_id"], polled_ids)
        self.assertNotIn(bad_item["item_id"], polled_ids)
        self.assertIn(open_item["item_id"], polled_ids)
        viewed = self.store.session(opened["session_id"])
        by_id = {entry["item_id"]: entry for entry in viewed["items"]}
        self.assertEqual(by_id[done_item["item_id"]]["resolution"]["decision"], "accept")
        self.assertEqual(viewed["counts"]["resolved"], 2)

    def test_poll_paging_and_purity(self) -> None:
        opened = self.store.open_session()
        items = [
            self.store.record(opened["session_id"], target={}, message=f"item {n}")
            for n in range(3)
        ]
        first_page = self.store.poll(opened["session_id"], limit=2)
        self.assertEqual(len(first_page["items"]), 2)
        self.assertEqual(first_page["seq"], self.store.session(opened["session_id"])["seq"])
        second_page = self.store.poll(
            opened["session_id"], since_seq=first_page["items"][-1]["seq"], limit=2
        )
        self.assertEqual(len(second_page["items"]), 1)
        self.assertEqual(second_page["items"][0]["item_id"], items[2]["item_id"])
        self.assertEqual(
            [entry["item_id"] for entry in first_page["items"]],
            [item["item_id"] for item in items[:2]],
        )
        before_lines = len(self._journal_lines())
        before_seq = self.store.session(opened["session_id"])["seq"]
        first_poll = self.store.poll(opened["session_id"])
        second_poll = self.store.poll(opened["session_id"])
        self.assertEqual(first_poll, second_poll)
        self.assertEqual(len(self._journal_lines()), before_lines)
        self.assertEqual(self.store.session(opened["session_id"])["seq"], before_seq)
        self.store.claim(items[0]["item_id"], "handler")
        polled = self.store.poll(opened["session_id"])
        self.assertEqual(polled["items"][0]["state"], "claimed")
        self.store.close_session(opened["session_id"], reason="done")
        closed_poll = self.store.poll(opened["session_id"])
        self.assertEqual(closed_poll["status"], "closed")
        self.assertEqual(len(closed_poll["items"]), 3)

    def test_restart_persistence(self) -> None:
        opened = self.store.open_session()
        open_item = self.store.record(opened["session_id"], target={}, message="open")
        claimed_item = self.store.record(opened["session_id"], target={}, message="claimed")
        claim = self.store.claim(claimed_item["item_id"], "handler")
        replied_item = self.store.record(opened["session_id"], target={}, message="replied")
        reply_claim = self.store.claim(replied_item["item_id"], "handler")
        self.store.reply(
            replied_item["item_id"], claim_token=reply_claim["claim_token"], outcome="done"
        )
        resolved_item = self.store.record(opened["session_id"], target={}, message="resolved")
        resolve_claim = self.store.claim(resolved_item["item_id"], "handler")
        self.store.reply(
            resolved_item["item_id"], claim_token=resolve_claim["claim_token"], outcome="done"
        )
        self.store.resolve(resolved_item["item_id"], decision="accept", by="owner")
        self.store.close()
        self.store = SteerStore(self.project)
        viewed = self.store.session(opened["session_id"])
        self.assertEqual(
            viewed["counts"], {"open": 1, "claimed": 1, "replied": 1, "resolved": 1}
        )
        by_id = {entry["item_id"]: entry for entry in viewed["items"]}
        self.assertEqual(by_id[open_item["item_id"]]["state"], "open")
        self.assertEqual(by_id[claimed_item["item_id"]]["claim_token"], claim["claim_token"])
        self.assertEqual(by_id[replied_item["item_id"]]["reply"]["outcome"], "done")
        self.assertEqual(by_id[resolved_item["item_id"]]["resolution"]["decision"], "accept")
        polled_ids = [entry["item_id"] for entry in self.store.poll(opened["session_id"])["items"]]
        self.assertEqual(polled_ids, [open_item["item_id"], claimed_item["item_id"]])
        self.assertEqual(len(self.store.sessions()), 1)

    def test_close_blocks_transitions_and_is_idempotent(self) -> None:
        opened = self.store.open_session()
        item = self.store.record(opened["session_id"], target={}, message="fix it")
        closed = self.store.close_session(opened["session_id"], reason="abandoned")
        self.assertEqual(closed["status"], "closed")
        with self.assertRaises(SteerError):
            self.store.record(opened["session_id"], target={}, message="too late")
        with self.assertRaises(SteerError):
            self.store.claim(item["item_id"], "handler")
        with self.assertRaises(SteerError):
            self.store.reply(item["item_id"], claim_token="claim-x", outcome="done")
        with self.assertRaises(SteerError):
            self.store.resolve(item["item_id"], decision="accept", by="owner")
        before_lines = len(self._journal_lines())
        again = self.store.close_session(opened["session_id"], reason="again")
        self.assertEqual(again["seq"], closed["seq"])
        self.assertEqual(len(self._journal_lines()), before_lines)
        self.store.close()
        self.store = SteerStore(self.project)
        viewed = self.store.session(opened["session_id"])
        self.assertEqual(viewed["status"], "closed")
        self.assertEqual(len(viewed["items"]), 1)
        self.assertEqual(self.store.sessions()[0]["status"], "closed")

    def test_pure_replay_rejects_bad_rows(self) -> None:
        rows = [
            {
                "seq": 1,
                "schema": STEER_SCHEMA,
                "type": "session.opened",
                "session_id": "session-abc",
                "item_id": None,
                "actor": "owner",
                "at": "2026-12-02T00:00:00+00:00",
                "payload": {"task_id": "task-a", "label": "live"},
            },
            {
                "seq": 2,
                "schema": STEER_SCHEMA,
                "type": "steer.recorded",
                "session_id": "session-abc",
                "item_id": "steer-abc",
                "actor": "owner",
                "at": "2026-12-02T00:00:01+00:00",
                "payload": {"kind": "steer", "target": {}, "message": "fix it", "item_key": None},
            },
            {
                "seq": 3,
                "schema": STEER_SCHEMA,
                "type": "steer.claimed",
                "session_id": "session-abc",
                "item_id": "steer-abc",
                "actor": "handler",
                "at": "2026-12-02T00:00:02+00:00",
                "payload": {"claim_token": "claim-abc"},
            },
        ]
        viewed = replay(rows)
        self.assertEqual(list(viewed), ["session-abc"])
        session = viewed["session-abc"]
        self.assertEqual(session["counts"]["claimed"], 1)
        self.assertEqual(session["items"][0]["state"], "claimed")
        self.assertEqual(session["items"][0]["claim_token"], "claim-abc")
        self.assertEqual(SteerStore.replay(rows), viewed)

        bad_type = copy.deepcopy(rows)
        bad_type[2]["type"] = "steer.unknown"
        with self.assertRaises(SteerError):
            replay(bad_type)
        bad_schema = copy.deepcopy(rows)
        bad_schema[0]["schema"] = 2
        with self.assertRaises(SteerError):
            replay(bad_schema)
        illegal = copy.deepcopy(rows[:2])
        illegal.append(
            {
                "seq": 3,
                "schema": STEER_SCHEMA,
                "type": "steer.replied",
                "session_id": "session-abc",
                "item_id": "steer-abc",
                "actor": "handler",
                "at": "2026-12-02T00:00:02+00:00",
                "payload": {
                    "claim_token": "claim-abc",
                    "outcome": "done",
                    "note": "",
                    "files": [],
                    "reply_key": None,
                },
            }
        )
        with self.assertRaises(SteerError):
            replay(illegal)
        unknown_session = copy.deepcopy(rows)
        unknown_session[1]["session_id"] = "session-nope"
        with self.assertRaises(SteerError):
            replay(unknown_session)
        duplicate_seq = copy.deepcopy(rows)
        duplicate_seq[1]["seq"] = 1
        with self.assertRaises(SteerError):
            replay(duplicate_seq)


if __name__ == "__main__":
    unittest.main()
