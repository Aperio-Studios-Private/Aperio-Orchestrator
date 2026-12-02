# Aperio vision — owner notes (branch `muse`, notes only)

**Status:** Notes only. No code change in this file. No merge without explicit owner approval.
**Branch:** `muse`, created from `main` at `21f97a976d5dbf15fd424a2a656ae7fab0da7a8a` on 2026-12-02. The branch name is `muse`, named after Muse. An earlier branch named `news` was created by mistake and was superseded by this branch; do not use `news` as the working branch.
**Source:** Owner interview in chat, 2026-12-02 (side chat, "Work on existing repository").
The owner described this from the start, in his own terms. This file records what he said
and what he delegated. It does not claim any of it is built yet. Where a decision was
delegated, this file says so; do not present a delegated choice as decided.
**Repository is public.** Do not add credentials, client data, email addresses,
phone numbers, private URLs, or local `.aperio` state to this repository.
See `docs/OWNER-REQUESTS.md` for the v2 request ledger and `HANDOFF.md` for the
current verified baseline. This vision note does not replace either one.

## 1. What Aperio is meant to become

A dream project: an orchestrator — called a skill or a tool by the owner — that helps
with vibe coding for any type of project: desktop apps, mobile apps, websites, CRM,
CMS, ERP, and anything else, across frontend, backend, and UI/UX.

It is meant to be much larger than the current v2 local tool. The owner said the
current build does not yet match what he has in mind. Treat that as an open gap,
not as a failure of the v2 baseline, which is recorded separately in `HANDOFF.md`
and `docs/STATUS.md`.

## 2. Problems it must prevent

From the owner's account, in his order of emphasis:

1. **Generic / slop output.** An agent asked to design something returns its own
   default, based on its training data, instead of a design fitted to the project.
2. **Fix loops.** Even capable agents get stuck, retry their own fix, and do not
   do what is needed: read the official documentation and learn the limitations.
3. **Starting work too early.** An agent asked to research starts building on its
   own, with no permission gate.
4. **Token and code bloat.** A one-line fix becomes many lines. The agent keeps
   writing instead of choosing the best, smallest solution.
5. **Pleasing the user over the project.** The agent gives the owner what was asked
   for, even when it conflicts with the project's rules, UI/UX laws, backend laws,
   best practice, structure, or scalability. Later this causes scalability problems.
6. **Breakage after deploy, hacks, and credential leaks.** Deploys break, systems
   are hacked, and credentials are pushed to GitHub. These are problems the
   orchestrator must help avoid.
7. **No plan shown before execution.** The agent does not show a plan, get it
   audited and checked, and wait for approval before the next step.

## 3. How it must work — research, plan, approval, then execution

For design work, the owner's example was a hero section or a CRM dashboard:

1. Do not start building directly. First gather enough data.
2. Look at references of the same type: live sites, award-winning work, competitors,
   marketplaces, and current trending design systems. Understand how the design
   should be done for that site, app, or dashboard.
3. Use the design rules for that type of work to build a plan for the design.
4. Audit and check the plan again, as needed.
5. Show the plan to the owner in the form: this is how I want to do it.
6. Only after owner approval, move to the next step and execute.

The same research-first, plan-first shape applies to fixing problems: read the
relevant official documentation first, understand the problem and its limitations,
and only then act. If the official documentation does not solve it, check
GitHub, community, and social platforms, or choose a better way if one exists.

## 4. Permission rule — every step, exact scope only

The owner requires permission at every step. If he says "research", the agent does
research only. If he says "plan", it plans only. It must do exactly what was asked,
no more and no less. This rule overrides any convenience shortcut in a host.

## 5. Host compatibility — all agents, no fixed order

There is no priority order. The owner uses all of the agents most of the time,
and more agents and tools will be added. The orchestrator must be built to be
compatible with as many agents as possible, including:

- Google Anti-Gravity
- Claude Codex (Claude / Codex hosts)
- OpenCode
- DeepSeek Harness / DeepSeek Harness desktop app
- Hermes, and other AI agents and tools to be named later

Compatibility with any single host must not be claimed without a per-host
verification run. In particular, DeepSeek Harness skill/MCP compatibility was
not verified in research done on 2026-12-02. See section 9.

## 6. Delivery form — delegated, not yet decided

The owner said he is not very technical and does not know whether a skill, a CLI
tool, or MCP would be best. He delegated the choice: choose whichever form, or
combination, best lets him control the agent for the basic requirements in this
file. No delivery form is decided in this note. Do not present skill-only,
CLI-only, or MCP-only as the owner's choice until a proposal is approved.

## 7. Research source selection — niche-dependent, not a fixed list

The owner did not fix a dedicated source list. Which sources come first depends
on the niche and on what is needed for that task. Examples he gave:

- For a hero section: check live sites of the same kind, award-winning work
  (for example through an Awards MCP), competitors, and sites in the same country
  or market as the target site, fitted to its content and elements.
- For a recurring problem: read the official documentation for that language or
  tool first; if that does not solve it, check GitHub, community, and social
  platforms, or choose a better way.

The orchestrator must decide the source order per task and be able to explain
why it chose that order. Do not hard-code one fixed order for all tasks.

## 8. Project rules — per-project systems, format delegated

Project rules depend on how the project is set up. The owner expects each project
to have a design system, a backend system, and documentation for them, done in
the way that works best. He delegated the best format and storage to the builder.
No rules format, file layout, or token system is decided in this note.

When a request conflicts with a project's rules, the orchestrator must not
silently obey the request. It must flag the conflict before execution, following
the permission rule in section 4. The exact refuse / warn / propose-alternative
behaviour is an open decision, not decided here.

## 9. Failure patterns found by research (2026-12-02, read-only)

Research was done on the public web on 2026-12-02. No files were changed for
that research. Evidence labels: **Documented** = peer-reviewed paper, vendor/CVE
disclosure, or reproduced experiment; **Reported** = a single experiment,
practitioner log, or secondary write-up; **Inference** = synthesis, not itself
measured. No statistic below is presented without its source and caveat in the
research handoff; do not lift a number from this summary without checking it.

1. **Generic UI defaults.** Unspecified choices collapse to the most probable
   output. Reference research helps but can create the next wave of defaults or
   import another site wholesale. Prevention: written direction and ban list
   before code, plus a visual diff against references and tokens.
2. **Fix loops without docs.** Intrinsic self-correction without external feedback
   does not reliably improve reasoning and can degrade it (Huang et al., ICLR
   2024, Documented). Prevention: stop after 2-3 failed attempts on the same bug,
   diagnose first, require a failing reproduction, verify API names against
   installed types, changelog, and official docs for the exact version.
3. **Token / code bloat.** Models passed tests while rewriting far more than
   needed in a controlled repair benchmark (Reported). Prevention: patch-only
   edits, minimal-edit instruction, diff-size budget, reuse check first.
4. **People-pleasing over rules.** RLHF rewards agreeable answers; rules buried
   in context lose salience. Prevention: written precedence (project rules >
   user request), conflict flag before execution, deterministic gates
   (token lint, accessibility and contrast checks, fresh-context review).
5. **Security and deploy failures.** Documented/Reported, Nov 2026: approval
   files containing secrets travelled with clones; a credential committed to a
   public repo was then used; prompt injection via issues/PRs reached CI secrets
   (CVE-2026-54316, CVE-2026-12537). Green CI alone does not prove a safe deploy.
   Prevention: project-level ignore rules for agent state, secret and history
   scanning, scoped short-lived credentials, untrusted content treated as data,
   and release verification against a real service/config, not only mocks.
6. **Missing approval gates.** Research turns into building and plans drift.
   Planning drift was 19.8% of failures in a taxonomy of 4,300 failed
   trajectories (Rao et al., July 2026, Documented). Prevention: read-only plan
   mode, frozen approved plan bound to a digest, approval invalidated on change,
   fresh-context reviewer.
7. **Multi-host compatibility is a folder and config problem.** Agent Skills
   became a vendor-neutral standard under the Linux Foundation's Agentic AI
   Foundation on 22 Oct 2026 (Reported). A skill is a folder with `skill/aperio/SKILL.md`
   plus optional scripts, references, and assets, but hosts scan different
   folders, so one canonical copy must be copied or symlinked into each, and
   slash commands and orchestration engines do not port even when `skill/aperio/SKILL.md`
   knowledge does. MCP config locations also differ per host. No source
   verified identical behaviour across Anti-Gravity, Claude, Codex, OpenCode,
   and DeepSeek Harness.

Cross-cutting inference (not a measured claim): research and plan in a
read-only phase against cited, version-pinned sources and live references;
freeze and approve the plan; execute with minimal, bounded, patch-only edits
under deterministic gates; verify with an external oracle and a reviewer who
did not build the work; log the trajectory so loops, drift, and silent success
are visible.

## 10. Pilot — websites first

No specific pilot project was planned. The owner currently has a lot of website
work, so starting with websites makes sense: website, portfolio, CRM dashboard,
and CMS design are the first kinds of work to prove the orchestrator with.
Success criteria for a pilot are not yet defined. Do not invent them.

## 11. Current state and gaps (verified 2026-12-02, read-only audit)

- This repository is public, despite the organization name. Confirm that
  visibility is intentional before adding anything sensitive. Nothing sensitive
  belongs in this tree.
- The v2 tool is a local, standard-library-only Python orchestrator with a
  bounded plan/approve/run/verify/review loop, gates, and tests claimed at 373.
  The test suite was not re-run locally in the 2026-12-02 audit, so the count
  was not independently re-verified then.
- A docs bug was found in that audit and not fixed on `main`: `apero` is used
  instead of `aperio` in README quick-start commands and in the status page.
  Fixing it is a separate chunk, on a branch, with owner approval. It is not
  part of this notes file.
- The safety model in `SECURITY.md` is detection, not OS prevention, outside
  `sandbox: true`. Reviewer identity is a label, not authentication. The audit
  ledger is unsigned. These limits must stay visible in any future proposal.

## 12. Open decisions — do not assume

- Delivery form: skill, CLI, MCP, or a combination (delegated, section 6).
- Rules storage: file layout and format for per-project design/backend systems
  and documentation (delegated, section 8).
- Research source order per niche, and which MCPs or live sources are required
  (niche-dependent, section 7).
- Refuse vs warn behaviour on a rule conflict (section 8).
- Per-host verification runs, including DeepSeek Harness and Hermes.
- Pilot success criteria and the first pilot project.
- Whether any part of this vision changes the v2 scope in `docs/PRD.md`.
  A scope change needs an explicit owner decision and a PRD update, not a
  silent edit in this file.

## 13. How to maintain this note

- Keep this file on the `muse` branch only until the owner approves a merge.
  Do not edit `main` for this work.
- When the owner adds a requirement, add it here in the same turn, with the
  date and the exact scope, and do not rewrite a decided item as if it were
  always true. If this file and `docs/OWNER-REQUESTS.md` disagree about v2,
  the code and `docs/STATUS.md` win for v2; raise the disagreement instead of
  silently picking one.
- Do not copy chat, memory, or private contact details into this file. The
  repository is the source of truth for an incoming agent, but only for what
  belongs in a public tree.
