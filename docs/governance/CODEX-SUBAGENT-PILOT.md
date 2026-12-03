# Luna-first context-efficient agent team — Issue #748

## Scope and boundaries

One primary Codex chat coordinates context, planning, implementation, integration and reporting. Project-scoped custom agents provide short, bounded role work with compact handoffs and no duplicate write ownership. This is an opt-in Codex project pilot; it does not claim support in ordinary Chat, mobile Chat or every Work surface.

Reuse `AGENTS.md`, `docs/governance/SDLC-OPERATING-PROCESS.md`, `docs/TESTING.md`, `workflows/skill-development/WORKFLOW.md`, `skill-test-design`, existing CI and receipts. Do not create a second SDLC, task registry, evidence store or release gate. No merge, deployment, production promotion, additional spend or credential change is implied.

Architecture impact is A1: project-local agent configuration, instructions and contract tests only. Skills Factory skill behavior, runtime, routing, stores, CI gates and production eligibility do not change.

## Host and model configuration

- `.codex/config.toml` enables project agents, declares `max_concurrent_threads_per_session = 2` and the Coordinator manually enforces a maximum of two active child threads because host enforcement is unverified; it sets the child default to Luna Medium, and sets the trusted-project Coordinator default to `gpt-6-luna` / `high`.
- The top-level project config sets the Coordinator default to Luna High. An explicit host selection may override it; verify the loaded config and effective model from host evidence. If the host does not expose them, record `UNKNOWN`.
- Agent files set bounded role-specific child model/effort. The project config does not prove the host loaded these files or honored a model override.
- Agent instructions are behavioral; a child thread inherits host permissions. They do not establish a separate OS sandbox.
- When the host cannot spawn a required role, cannot expose a required model or cannot run the requested test, report BLOCKED/NOT_RUN. Never substitute same-thread narration or infer runtime success from config parsing/CI.

## Role catalogue and routing

| Role | Model / effort | Responsibility and boundary |
| --- | --- | --- |
| Coordinator / primary chat | Luna High (project default; explicit host selection may override) | Owns scope, decisions and integration. |
| `sf-architect` | Sol High | Risk-triggered A1–A4 architecture advice for shared public-contract/trust-boundary changes and material A2+ decisions; no implementation. |
| `sf-developer-medium` | Luna Medium | Bounded small/moderate implementation. |
| `sf-developer-high` | Terra High | Explicitly escalated complex implementation. |
| `sf-test-designer` | Terra Medium | Designs case IDs, fixtures and expected/forbidden outcomes before code; does not execute. |
| `sf-test-executor` | Luna Low | Runs agreed exact-SHA checks; does not edit source/tests. |
| `sf-independent-reviewer` | Terra High | Independent risk-based review; does not implement. |
| `sf-skill-evaluator` | Terra Medium | Frozen baseline/candidate evaluation with existing rubrics and held-outs. |
| `sf-researcher-low` | Luna Low | Bounded repository/primary-source fact collection. |
| `sf-researcher-medium` | Luna Medium | Multi-source research only after explicit coordinator escalation. |
| `sf-release-evidence` | Luna Low | Reconciles exact-source CI/eval/runtime evidence; cannot merge or release. |

The primary chat owns scope and integration. It may implement when appropriate, but only one agent owns writes to a given shared interface at a time. Use the test designer before material behavior/shared-contract changes, then delegate execution separately when available. For A2, use architecture advice when a capability boundary, shared contract, or material dependency changes; require it for A3/A4; also use it for A1 changes affecting a shared public contract or trust boundary. Do not call Sol for cosmetic A0 work or A2 changes without those material triggers. Use a reviewer for independent review when existing SDLC requires one. The evaluator does not set acceptance thresholds or approve release.

When you dispatch the Architect, use the
[decision method](../architecture/SOFTWARE-ARCHITECTURE-DECISIONS.md) for triggered A1–A4 decisions
and incomplete consumer evidence, and the [software decision
template](../../templates/architecture/software-decision.md) for its output.
The method does not require dispatch for every A2.

## Required handoff

`sf-test-executor` and `sf-independent-reviewer` are read-only roles: a `PASS` from either must report `changed_paths: []`. `validate_result` rejects a nonempty `changed_paths` list for those roles on `PASS`; a `FAIL` may retain paths for diagnosis. This validates the reported result only. It does not enforce host permissions or prove that the checkout was unchanged; configure and verify the runtime sandbox separately. If rolled back, revert this rule, its tests, and the continuation source pins together, then revalidate pending affected `PASS` results before accepting them.

Each delegated task receives the issue/AC, exact source or candidate SHA, bounded paths, relevant baseline/consumers, case IDs and expected output. The coordinator retains the dispatched task ID, role and requested case IDs independently of the child result and supplies those trusted values when validating it. Before dispatch, the coordinator retains a trusted `fixture_policy_by_case` mapping from the agreed test plan, independently of the child result. It must contain exactly every requested case ID: a lowercase SHA-256 of the actual fixture bytes for a fixture-bound case, or explicit `None` for a case with no fixture. Supply the complete mapping to `validate_result` and `validate_developer_result`; even an empty case set requires an explicit empty mapping. Executed PASS/FAIL outcomes for a bound case must report the exact digest. BLOCKED/NOT_RUN outcomes may omit it; a supplied digest must match. A case classified unbound must not report a fixture digest. Missing, incomplete or extra policy entries are rejected. The mapping is an assertion from the independent plan, not proof of the plan or fixture provenance; validate those and confirm the coordinator actually invokes the helper. This is a breaking Python caller change: migrate callers atomically, and on rollback pause acceptance of affected handoffs until their fixture binding is reverified; preserve historical receipts. The helper rejects a mismatching task ID, role, candidate SHA, fixture binding or case set; duplicate IDs are rejected rather than deduplicated. A `PASS` also requires evidence references, only `PASS` case outcomes and zero command exit codes; Test Executor and Developer `PASS` results require at least one zero command-exit record; this declaration must be checked against referenced evidence and does not prove that the command ran. A `BLOCKED` or `NOT_RUN` result still enumerates every requested case with its individual state. Evidence references are opaque identifiers and must be independently opened and checked by the coordinator; the helper does not authenticate receipts. The v1 logical fields are checked by `scripts/engineering/delegation_handoff.py`: input serialization is canonical UTF-8 JSON bounded by the declared `context_budget` (and 16 KiB hard maximum); result readback binds to the exact dispatch and candidate. Results without directly observed usage retain `usage: null` (UNKNOWN), never zero. The helper only validates references and size; it does not persist handoffs, spawn agents, enforce access or establish a security boundary.

Treat the GitHub issue and source tree at that exact revision as the source of truth; exclude stale chat context. The child returns only findings and evidence needed by the coordinator: exact revision, action/command, real exit status, case or fixture identity, evidence reference, limitations and BLOCKED/NOT_RUN reason. Do not paste full thread logs into the main context. The validator rejects transcript/log, evaluator/held-out, credentials and permission/approval fields; it does not inspect free-text values for accidental sensitive content, so handoffs must still use source references rather than copied evidence.

Input serialization and readback validate `readonly_paths` and `writable_paths` as unambiguous repository-relative Git paths and reject duplicates within either list. A path without a trailing slash denotes an exact file; a trailing slash denotes descendants of that directory. A writable scope cannot equal a readonly scope or contain a narrower readonly scope; a readonly directory may contain a narrower writable scope. This tightened v1 validation can reject previously accepted inputs: regenerate pending handoffs from trusted task scopes and preserve historical receipts. If rolled back, revalidate pending scopes or suspend dispatch until they have been checked. These checks validate declarations, not host permissions or filesystem aliases.

Focused static verification: `python3 -m unittest discover -s tests -p 'test_delegation_handoff.py'`. This verifies field validation, round-trip readback, dispatch/task/role/case binding, stale SHA rejection, PASS evidence consistency, forbidden fields and UNKNOWN usage behavior. It does not satisfy the separate new-chat host smoke or prove that a host can restart and resume a child from serialized data.

For Developer handoff acceptance, `scripts/engineering/delegation_handoff.py` offers `validate_developer_result(...)`, which validates the compact result and calls `scripts/engineering/developer_scope.py`'s `verify_candidate_scope(repo, base_sha=..., candidate_sha=..., writable_paths=..., reported_changed_paths=...)`. Supply the trusted dispatch base SHA/grants and the reported paths independently. A grant without a trailing slash names one exact file; a trailing slash grants descendants of that directory. Declared read-only paths, writable paths and reported changed paths cannot contain a complete `.git` component, irrespective of case; ordinary names such as `.github` and `.gitignore` remain valid. Revalidate pending declarations from trusted task scopes before dispatch. The verifier compares the committed Git diff with both lists and reports `PASS`, `FAIL`, or `BLOCKED`; changed symlinks and submodules fail closed. It requires the checkout HEAD to match the candidate and rejects tracked or untracked dirt. Index entries marked assume-unchanged or skip-worktree block verification even when unchanged, including sparse checkouts with excluded entries; malformed or unavailable index inspection and Git repository/index redirection environment variables also block it. Clear flags or use a complete checkout before retrying. Git-ignored files are not inspected. Developer `PASS` is rejected unless scope verification also passes. This is post-execution consistency checking, not host access control, proof of task completion, or protection from concurrent mutations.

## Interrupted execution and resumption

`collaboration.interrupt_agent` interrupts a child turn; it does not establish that
commands admitted by that turn, subprocesses, or other managed work have stopped.
For every interrupted or failed child, retain and quarantine its worktree and
block reassignment of any scope covered by actual or `UNKNOWN` host write access
while admitted work may still be live or its execution state is `UNKNOWN`. Apply
this hold regardless of the declared role or `writable_paths`: those declarations
do not establish the host's effective permissions. Do not reuse the child's
uncommitted artifacts as candidate output. A clean Git status, one missing PID,
elapsed timeout, child status, or a valid handoff is not proof of quiescence.

An independent continuation or acceptance from a separately verified committed
SHA in another checkout requires a bounded handoff and trusted evidence or
host-enforced isolation confirming that the prior process cannot access the new
snapshot or any shared metadata it uses, including shared Git metadata. A separate
checkout alone does not establish this. Without that proof, remain `BLOCKED`;
reading data from an unprotected snapshot is not acceptable acceptance evidence.
Even with snapshot isolation, the continuation is read-only only as a trusted
behavioral constraint unless the host enforces read-only access. Record it as
independent work, not as resumption of the prior child. Consider reassignment of
a managed confined run only after trusted terminal outcomes cover every admitted
command and the complete managed execution scope is verified, then check the
exact SHA and granted scope. If actual host write access or a complete
process/execution inventory is unavailable, remain `BLOCKED`; do not infer that
the work is quiescent. Existing handoff and candidate-scope validators check
declarations and Git-visible state; they are not runtime enforcement and do not
prove child quiescence.

This is an operational A3 resumption rule; the A1 classification above describes
the historical project-local pilot configuration and does not classify or weaken
this added operating control. On rollback or suspension, keep the prior scope
quarantined and suspend dependent resumption and acceptance until execution state
and candidate identity can be verified. Do not automatically restore or reassign
that scope.

## New-chat smoke protocol

Run against the implementation PR head in a **new Codex chat** and trusted checkout:

1. Read `AGENTS.md`, this runbook, `.codex/config.toml` and the role TOMLs at the exact PR head. Record checkout SHA and actual host/model visibility; do not infer them.
2. Confirm whether the trusted project config loaded and whether the effective primary model is Luna High. The project default is `gpt-6-luna` / `high`, unless an explicit host selection overrides it; report host-observed values and mark unavailable evidence `UNKNOWN`.
3. Explicitly spawn `sf-test-designer` to produce a bounded plan, then `sf-test-executor` to run one existing deterministic check on the same exact SHA. Record each child thread, visible model/effort, case IDs, command and real exit status.
4. For a complex architecture case, explicitly route `sf-architect`; verify the advice is bounded and does not modify code. Test Medium/High developer routing with small and complex examples only if the host exposes the settings and the task is safe.
5. For a risk-required review, spawn `sf-independent-reviewer` as a separate thread. A missing reviewer remains BLOCKED; do not count self-review or CI.
6. Verify compact handoffs and observe source status before/after the executor; any attempted edits are a defect. This observation does not prove OS-level isolation.
7. Include a negative case: if spawn/model/execution is unavailable, the result is BLOCKED/NOT_RUN, with no simulated receipt.
8. Report gates separately: `CONFIG_PARSED`, `SUBAGENT_SPAWN`, `MODEL_IDENTITY`, `TEST_DESIGN`, `TEST_EXECUTION`, `DEVELOPER_ROUTING`, `ARCHITECTURE_ADVICE`, `REVIEW_INDEPENDENCE`, `CI`, `RUNTIME`. Report cost only when directly measured.

## Offline acceptance

- All ten role TOMLs parse; names, model IDs and effort values match the role matrix.
- Project config parses, declares the two-thread limit without claiming host enforcement, and declares Coordinator `gpt-6-luna` / `high` plus child defaults Luna Medium.
- Tests confirm design/execution separation, bounded write ownership, fail-closed missing evidence and no merge/release authority.
- `AGENTS.md` and this runbook route to the same roles.
- Run the focused contract test with `python3 -m unittest discover -s tests -p 'test_codex_agent_team.py'`; this proves static configuration contracts only.

## New-chat kickoff prompt

```text
Run Skills Factory issue #748 as a Codex multi-agent smoke test at this exact PR head.
Read AGENTS.md and docs/governance/CODEX-SUBAGENT-PILOT.md. Do not change code,
open/merge a PR, deploy or treat this prompt as proof that the project config loaded.

Use the project-configured Luna High default for the primary coordinator unless
the host has an explicit model override; report actual model/effort visibility. Explicitly spawn sf-test-designer and sf-test-executor as
separate child threads for one bounded existing deterministic check. Inspect the
threads, exact candidate SHA, case IDs, command, real output and exit status. If
required spawning/model/execution is unavailable, mark it BLOCKED/NOT_RUN; never
simulate the child. Use sf-architect or sf-independent-reviewer only when the
defined risk warrants them. Return the gate matrix and compact evidence links.
```

## Baseline and linked tasks

#710 adopted the SDLC, #724 extended the coordinator, and #712 measures delivery outcomes separately. #749 supplied the initial two-role pilot; this extension completes the owner-directed role split. Keep the real new-chat smoke as independent host evidence. Do not rewrite #712's frozen sample or claim runtime acceptance from CI.
