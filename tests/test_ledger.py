from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aperio.ledger import (
    DIGEST_VERSION,
    SNAPSHOT_SCHEMA,
    LedgerError,
    LedgerStore,
    compute_digest,
)
from aperio.store import Project


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="aperio-ledger-")
        self.root = Path(self.temp.name)
        self.project = Project.init(self.root, name="ledger-test")
        self.store = LedgerStore(self.project)

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def test_append_returns_ordered_entries_with_defaults(self) -> None:
        first = self.store.append(
            "builder", "auditor", "first fact", task_id="task-a", kind="fact"
        )
        second = self.store.append(
            "auditor", "builder", "a decision", task_id="task-a", kind="decision"
        )
        self.assertEqual(first["thread_id"], "task-a")
        self.assertEqual(first["kind"], "fact")
        self.assertIsNone(first["supersedes_id"])
        self.assertIsNone(first["entry_key"])
        self.assertLess(first["id"], second["id"])
        entries = self.store.entries("task-a")
        self.assertEqual(
            [entry["id"] for entry in entries], [first["id"], second["id"]]
        )
        self.assertEqual(self.store.get(first["id"])["body"], "first fact")

    def test_append_validation_refuses_bad_input(self) -> None:
        with self.assertRaises(LedgerError):
            self.store.append("builder", "auditor", "   ", task_id="task-a")
        with self.assertRaises(LedgerError):
            self.store.append("   ", "auditor", "body", task_id="task-a")
        with self.assertRaises(LedgerError):
            self.store.append("builder", "   ", "body", task_id="task-a")
        with self.assertRaises(LedgerError):
            self.store.append("builder", "auditor", "body", task_id="   ")
        with self.assertRaises(LedgerError):
            self.store.append(
                "builder", "auditor", "body", task_id="task-a", kind="chat"
            )
        with self.assertRaises(LedgerError):
            self.store.append("builder", "auditor", "x" * 100_001, task_id="task-a")
        with self.assertRaises(LedgerError):
            self.store.append(
                "builder", "auditor", "body", task_id="task-a", supersedes_id=9999
            )
        with self.assertRaises(LedgerError):
            self.store.append(
                "builder",
                "auditor",
                "body",
                task_id="task-a",
                entry_key="k" * 129,
            )
        other = self.store.append("builder", "auditor", "other task", task_id="task-b")
        with self.assertRaises(LedgerError):
            self.store.append(
                "builder",
                "auditor",
                "body",
                task_id="task-a",
                supersedes_id=other["id"],
            )

    def test_entry_key_is_idempotent_per_task(self) -> None:
        first = self.store.append(
            "builder", "auditor", "once", task_id="task-a", entry_key="key-1"
        )
        again = self.store.append(
            "builder", "auditor", "different body", task_id="task-a", entry_key="key-1"
        )
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["body"], "once")
        self.assertEqual(len(self.store.entries("task-a")), 1)
        other_task = self.store.append(
            "builder", "auditor", "once", task_id="task-b", entry_key="key-1"
        )
        self.assertNotEqual(other_task["id"], first["id"])

    def test_digest_changes_on_append_and_differs_across_tasks(self) -> None:
        empty = self.store.digest("task-a")
        self.assertEqual(empty["digest"], compute_digest("task-a", []))
        self.assertEqual(empty["entry_count"], 0)
        self.assertEqual(empty["last_seq"], 0)
        first = self.store.append("builder", "auditor", "one", task_id="task-a")
        after_one = self.store.digest("task-a")
        self.assertNotEqual(after_one["digest"], empty["digest"])
        self.assertEqual(after_one["entry_count"], 1)
        self.assertEqual(after_one["last_seq"], first["id"])
        self.store.append("builder", "auditor", "two", task_id="task-a")
        after_two = self.store.digest("task-a")
        self.assertNotEqual(after_two["digest"], after_one["digest"])
        self.store.close()
        self.store = LedgerStore(self.project)
        self.assertEqual(self.store.digest("task-a"), after_two)
        other = self.store.digest("task-b")
        self.assertNotEqual(other["digest"], after_two["digest"])

    def test_digest_is_unaffected_by_ack(self) -> None:
        entry = self.store.append("builder", "auditor", "one", task_id="task-a")
        before = self.store.digest("task-a")
        self.store.ack(entry["id"], "auditor")
        self.assertEqual(self.store.digest("task-a"), before)
        snapshot = self.store.snapshot("task-a")
        self.assertEqual(snapshot["digest"], before["digest"])

    def test_ack_is_per_actor_and_idempotent(self) -> None:
        entry = self.store.append("builder", "auditor", "one", task_id="task-a")
        before = self.store.get(entry["id"])
        first_ack = self.store.ack(entry["id"], "auditor")
        self.assertEqual(first_ack["entry_id"], entry["id"])
        self.assertEqual(first_ack["actor"], "auditor")
        self.assertIsNotNone(first_ack["ack_at"])
        again = self.store.ack(entry["id"], "auditor")
        self.assertEqual(again["ack_at"], first_ack["ack_at"])
        second_actor = self.store.ack(entry["id"], "builder")
        self.assertIsNotNone(second_actor["ack_at"])
        self.assertEqual(self.store.get(entry["id"]), before)
        self.assertEqual(
            self.store.snapshot("task-a")["entries"][0]["acks"], ["auditor", "builder"]
        )
        with self.assertRaises(LedgerError):
            self.store.ack(9999, "auditor")
        with self.assertRaises(LedgerError):
            self.store.ack(entry["id"], "   ")

    def test_snapshot_shape_for_populated_and_empty_tasks(self) -> None:
        first = self.store.append("builder", "auditor", "one", task_id="task-a")
        second = self.store.append("builder", "auditor", "two", task_id="task-a")
        third = self.store.append("builder", "other", "three", task_id="task-a")
        self.store.ack(first["id"], "zeta")
        self.store.ack(first["id"], "alice")
        self.store.ack(first["id"], "auditor")
        self.store.ack(second["id"], "builder")
        snapshot = self.store.snapshot("task-a")
        self.assertEqual(snapshot["schema"], SNAPSHOT_SCHEMA)
        self.assertEqual(snapshot["digest_version"], DIGEST_VERSION)
        self.assertEqual(snapshot["task_id"], "task-a")
        self.assertEqual(snapshot["entry_count"], 3)
        self.assertEqual(snapshot["last_seq"], third["id"])
        self.assertTrue(snapshot["complete"])
        self.assertEqual(snapshot["digest"], self.store.digest("task-a")["digest"])
        self.assertEqual(snapshot["entries"][0]["acks"], ["alice", "auditor", "zeta"])
        self.assertEqual(snapshot["unacked"], [second["id"], third["id"]])
        empty = self.store.snapshot("task-empty")
        self.assertEqual(empty["entry_count"], 0)
        self.assertEqual(empty["last_seq"], 0)
        self.assertEqual(empty["entries"], [])
        self.assertEqual(empty["unacked"], [])
        self.assertTrue(empty["complete"])
        self.assertEqual(empty["digest"], compute_digest("task-empty", []))

    def test_snapshot_pagination_and_staleness(self) -> None:
        self.store.append("builder", "auditor", "one", task_id="task-a")
        self.store.append("builder", "auditor", "two", task_id="task-a")
        self.store.append("builder", "auditor", "three", task_id="task-a")
        whole = self.store.digest("task-a")
        first_page = self.store.snapshot("task-a", limit=2)
        self.assertEqual(len(first_page["entries"]), 2)
        self.assertFalse(first_page["complete"])
        self.assertEqual(first_page["digest"], whole["digest"])
        self.assertEqual(first_page["entry_count"], 3)
        second_page = self.store.snapshot(
            "task-a", since_id=first_page["entries"][-1]["id"], limit=2
        )
        self.assertEqual(len(second_page["entries"]), 1)
        self.assertTrue(second_page["complete"])
        self.assertEqual(second_page["digest"], whole["digest"])
        self.store.append("builder", "auditor", "four", task_id="task-a")
        self.assertNotEqual(self.store.snapshot("task-a")["digest"], whole["digest"])

    def test_restart_persistence(self) -> None:
        entry = self.store.append("builder", "auditor", "persist me", task_id="task-a")
        self.store.ack(entry["id"], "auditor")
        before_digest = self.store.digest("task-a")
        self.store.close()
        self.store = LedgerStore(self.project)
        entries = self.store.entries("task-a")
        self.assertEqual([item["id"] for item in entries], [entry["id"]])
        self.assertEqual(entries[0]["body"], "persist me")
        self.assertEqual(self.store.digest("task-a"), before_digest)
        self.assertEqual(
            self.store.snapshot("task-a")["entries"][0]["acks"], ["auditor"]
        )

    def test_supersede_keeps_superseded_entry_readable(self) -> None:
        original = self.store.append(
            "builder", "auditor", "first version", task_id="task-a", kind="decision"
        )
        before = self.store.digest("task-a")
        correction = self.store.append(
            "builder",
            "auditor",
            "corrected version",
            task_id="task-a",
            kind="decision",
            supersedes_id=original["id"],
        )
        self.assertEqual(correction["supersedes_id"], original["id"])
        self.assertEqual(self.store.get(original["id"])["body"], "first version")
        self.assertNotEqual(self.store.digest("task-a")["digest"], before["digest"])
        self.assertEqual(len(self.store.entries("task-a")), 2)


if __name__ == "__main__":
    unittest.main()
