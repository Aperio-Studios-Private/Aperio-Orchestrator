# Overnight work plan — owner-authorized, 2026-12-02

**Branch:** `muse` only. No edits to `main`. No merge without explicit owner approval.
**Authorization:** Owner, 2026-12-02 02:07 +06, while going to sleep: work in small
chunks, verify each chunk, check whether it works, improve if needed, no
intermediate proposal from the owner. He wants the best system he described.
This file is the plan. It is not a claim that any chunk below is built.

**Local-execution limit — read before verifying:** A local copy of this
repository was previously flagged by an execution-risk check. Do not clone,
check out, import, install, build, test, or open that local copy in an editor,
and do not run git/package-manager commands inside it, until the risk has been
explained to the owner in plain words and he has explicitly decided. Verification
for overnight chunks is therefore: (1) read the pushed file back from GitHub on
`muse`, (2) check that only the intended files changed, (3) check GitHub CI on
the `muse` branch, (4) report honestly what CI did and did not prove. Do not
claim a local test run that did not happen.

## What the owner asked for overnight (2026-12-02)

1. **Live command, Impeccable-Live-inspired, improved.** While a dev server
   runs for a target project, a browser overlay/popup lets the owner tap an
   element, say in plain words what is wrong or what to change, and get that
   fix made. The owner copied/inspired this from the Impeccable skill's live
   system. Do not copy Impeccable code, rules, or in-page JS. Design an
   Aperio-native version, stdlib-only Python, that fits Aperio's approval
   model: a live steer is still a bounded, approved change, not a bypass.
2. **AI-slop detector, scan-based, improved/best.** Scan a target project's
   output (HTML/CSS/text) and flag AI-slop-like patterns, so they can be
   detected before they ship. Rules must be original and tied to the target
   project's own design system/tokens and to a written ban list, not copied
   from another tool's fixture set.
3. **Multi-agent shared context.** Multiple agents working at once must not
   lose context and must be able to work together. Extend, do not duplicate,
   the existing durable message store (`src/aperio/mesh.py`, `src/aperio/mediator.py`,
   `docs/COORDINATION.md`), which is currently a local SQLite mailbox, mainly
   builder/auditor, with identity as a label, and with live two-host exchange
   explicitly unproven.

## Inventory findings (read-only, GitHub, `muse` branch, 2026-12-02)

- No file or code search hit for "impeccable" or "slop" in the repository
  (code search returned 0, incomplete_results=true, so treat as "not found
  by that search", not as proof of absence in every file; the known module
  list in HANDOFF.md has no such module).
- `src/aperio/dashboard.py` renders a **read-only** status page. No live
  server, no browser overlay, no tap-to-fix.
- `src/aperio/mcp.py` is a **read-only** MCP facade (next, explain, status,
  lessons, doctor). Write tools are excluded by design.
- `src/aperio/skillspector.py` is a static skill scanner (prompt-injection /
  skill risk), not a design-output slop detector. Do not confuse the two.
- `src/aperio/mesh.py` / `src/aperio/mediator.py` give a durable local mailbox. A live
  two-host exchange still has to be proven separately.
- Impeccable reference (read-only, local skill source, HEAD `2ef15b93`):
  live mode boots a helper server, injects overlay JS into the page served
  by the project's own dev server, polls for generate/steer/accept/discard
  events, keeps an append-only session journal, and cleans up markers on
  accept. Use this only as a pattern reference: helper + overlay + poll +
  journal + cleanup. Do not copy its implementation, event names, or rules.

## Chunks — small, one at a time, verify before the next

- **Chunk 1 — Slop detector core (first).** New stdlib-only module, e.g.
  `src/aperio/slop.py`, plus tests in `tests/test_slop.py`, following the
  existing `src/aperio/skillspector.py` pattern (deterministic, scored findings,
  severity bands, no execution of scanned content). Rules: generic-gradient
  / shine-sweep placeholders, purple-blue default gradients, emoji in UI,
  lorem/placeholder text presented as real content, invented stats or
  credentials, off-palette colours when a token file is supplied, and
  repeated generic hero/card copy. Every rule needs a should-flag and a
  should-pass case. Wire a read-only CLI command only if the existing CLI
  pattern allows it without weakening approval gates; otherwise expose the
  module and document the CLI as deferred. Max 3 fix attempts. Stop and
  report if CI fails after that.
- **Chunk 2 — Shared-context ledger.** Extend the mesh store with a
  versioned context record: one canonical context digest per task, append-only
  entries, sender/recipient/task/thread, ack tracking, and a "context
  snapshot" read that a new agent can load without chat history. No new
  transport, no network, no identity claims beyond a label. Tests for
  append, read, ack, and digest change on new entries.
- **Chunk 3 — Live-steer spec and minimal prototype (spec first).**
  Write the spec first: helper server scope, overlay contract, event types,
  poll loop, journal, cleanup, and how a steer becomes an approved bounded
  plan change. Build only the smallest prototype that can be verified
  without a browser: event journal + poll/reply state machine + cleanup.
  Browser overlay and dev-server integration are deferred until the state
  machine is verified. Do not weaken CSP, do not inject into production,
  do not auto-apply edits without the approval model.
- **Chunk 4 — Integration and gates.** Wire slop scan and context snapshot
  into readiness/review as advisory findings only, unless the owner
  approves a blocking gate. Update `docs/STATUS.md` only with measured
  results, update `HANDOFF.md` architecture map only for modules that
  actually landed, and run `aperio drift` expectations through CI.

## Verification per chunk

1. Push only to `muse`. Read the file back from GitHub. Confirm the diff
   touches only the chunk's files.
2. Check GitHub CI for the `muse` branch. Report the CI result by name
   and link. A green CI run proves the pushed tests passed in CI; it does
   not prove browser, multi-host, or production behaviour.
3. If a chunk fails, fix at most 3 times, then stop that chunk and report
   the failure with evidence. Do not start the next chunk on top of a
   failed one.
4. No secrets, no credentials, no personal contact details in the tree.
   The repository is public.

## Morning review — owner approval still required for

- Merging `muse` into `main`.
- Any blocking gate (slop scan blocking a run, live steer auto-applying).
- Any per-host compatibility claim (Anti-Gravity, Codex, OpenCode,
  DeepSeek Harness, Hermes). None is claimed in this plan.
- Any local test run of this repository (see local-execution limit above).
