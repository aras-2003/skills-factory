# Runtime eval protocol

This directory defines the evidence boundary for runtime evaluations.

## Isolation rule

The executor receives only files ending in `.input.md` plus the runtime catalog needed for the case. It must never receive files ending in `.rubric.yaml`, expected routing, expected answer, PASS/FAIL criteria, or evaluator notes.

There is no single universal runtime registry. R18 composes Commerce cases from `evals/runtime-fixtures.yaml`, natural-routing cases from `evals/routing/registry.yaml`, split executive-role cases and supplemental routing regressions. Its active definition is `evals/campaigns/runtime-validation-2026-10-r18/campaign.yaml`; all active cases are pinned to Lab. Production-only fallback regressions are explicitly excluded because a Lab run cannot establish Production catalog behavior. R17 retains the historical 36 PASS / 9 FAIL transcript verdicts. R16 remains the historical inline-visual campaign.

`skill-release-review-2026-10` is an isolated meta-skill runtime campaign. It exercises five release-gate decisions against the candidate Lab package and records the exact source revision, Lab package identity, skill digest, executor-input hashes and evaluator-rubric hashes. The executor pack contains only prompts and the Lab artifact; rubrics remain in the repository. The R16 campaign definition and pin remain unchanged. Its behavior pin excludes only `skills/meta/skill-release-review/SKILL.md` when the dedicated campaign validates the matching candidate version.

`systemic-risk-signals-2026-10` is a source-scoped candidate campaign for the systemic signal registry and its portfolio evidence boundaries. It has four synthetic runtime cases and a hash-bound exact behavior scope; `runtime_status: NOT_RUN` and `release_approved: false` remain until independent Site execution and review. It does not amend R20 or its receipts.

Validate and prepare it with:

- `python scripts/eval/skill_release_campaign.py validate`
- `python scripts/eval/skill_release_campaign.py prepare --lab .tmp/lab --output .tmp/runtime-campaign-skill-release-review`

The Lab packager copies only executor inputs.

## Test-suite validation vs execution

`scripts/validate/validate_tests.py` statically validates the definitions under both `skills/**/tests/cases.yaml` and `workflows/**/tests/cases.yaml`: YAML, schema, IDs and required assertion fields.

That validator does **not** execute the behavioral assertions against a model/runtime. In particular, the `oaf-health-check` confidence cases are planned behavioral regressions until an actual evaluator/runtime run executes them. A structurally valid case is not runtime PASS.

## Evidence receipts

Use `receipt.py` to create or validate a record. `NOT_RUN` is a first-class status and is required when runtime/model access is unavailable. Historical narrative summaries are not receipts for a later component version.

A receipt binds evidence to input/rubric digests and a source revision. It also records runtime/model identity, reasoning setting, available catalog/tools, prompt, actual output and trace digests, reviewer, assisted/unassisted state, and separate source-component vs packaged runtime-artifact identity where available. Historical receipts can be validated against their recorded source revision.

Codex role-routing evidence is a separate v1.2 sidecar (the validator also accepts v1.0/v1.1 records under their original rules) governed by `docs/governance/CODEX-ROLE-OBSERVABILITY.md`. It records the structured Architect trigger, requested profile, host-visible dispatch/execution, coordinator time bounds, and independent timing assessment. Its task reference links to the existing Issue/PR or evaluation receipt; do not replace an evaluation receipt's `execution.tool_trace_path`, which remains the actual tool trace. The sidecar does not replace an evaluation verdict or change its PASS rules. Validate stored sidecars with `python scripts/eval/role_decision_record.py validate`; the default scan is `evals/results/role-decisions/`. Unknown host model/effort values must include a reason and must not be inferred from requested settings. Exact host timestamps remain null when the host does not expose them; coordinator bounds are distinct evidence.

New receipts record `outcome` (`passed`, `failed`, or `null`) separately from `execution_state` (`executed`, `blocked`, `awaiting_runner`, `no_steps`, or `not_executed`). `evaluation.status` remains as a compatibility field for existing tooling. A `NOT_RUN` receipt must have a null outcome, a non-executed state, and a reason; `PASS`, `FAIL`, and `REVIEW_REQUIRED` require `execution_state=executed`. The fields are optional when validating historical 1.0 receipts, but when either new field is present both are required and checked against the compatibility status.

For example, record infrastructure deferrals with `--status NOT_RUN --execution-state awaiting_runner --execution-state-reason "No runner assigned"`. Do not encode a status mismatch or an inability to reach a page as `CLOSED`: use `FAIL` only when the executed test's stated requirement failed, and use `NOT_RUN` with the appropriate execution state when no verdict can be reached.

An assisted run cannot be recorded as PASS.

## Imported update consistency preflight

`scripts/eval/external_update_evaluation.py` provides an offline, one-case
`preflight_imported_update(...)` for preliminary byte and binding checks. It is
not a U2 evaluator. The caller supplies approved local roots and separate trusted
pins for the plan, grades, and a baseline decision document. The document must
match the caller's exact supplied baseline tuple. File paths are read under these
roots using descriptor-relative, no-follow opens and rejects files with multiple
hardlinks; the caller must control the roots and trust inputs. Concurrent changes
to regular files or their link counts cannot be completely excluded; use a trusted,
quiescent evidence directory and treat hashes as the bytes actually read. A `PREFLIGHT_PASSED` result only means the checks in
this function matched and always reports `NOT_EVALUATED`, `NOT_AUTHORIZED`, no
report and no delta. Pins do not establish the author or authority of a decision,
independence of a grader, valid intake, source or artifact lineage, receipt
schema, actual execution, package identity, or runtime acceptance. Those checks
are required separately before a real comparison and are not provided by preflight.
The plan and grade documents are private preflight inputs, not replacements for
existing receipts, v1 reports, or release manifests.

`evaluate_imported_update(...)` composes U1 impact, two caller-attested intake
reviews and receipts, source snapshots, evaluation receipts and v1 reports for one
`IMPORTED` skill in the `source-offline` channel. The intake manifests it checks
describe upstream intake, not packaged artifacts. An offline comparison always
returns `NOT_AUTHORIZED`, runtime and grader independence `UNKNOWN`, and package
status `BLOCKED`. Callers must authenticate the separately supplied baseline
decision, provenance registry, intake review and evaluation pins; equal hashes do
not establish authority or independence. Only identical full case definitions
and verbatim prompts matching the pinned case input are compared. This
bounded mode requires trusted data and coordinator-owned private workspaces with
no concurrent writes. The host does not enforce that isolation, so no protection
against a malicious co-tenant or all filesystem races is asserted. Other
channels remain blocked pending their own artifact and runtime validation.

`receipt.validate_u2_resolved_receipt(...)` performs a narrower pure comparison
of one receipt against previously resolved facts. The caller must independently
supply the trusted canonical receipt schema and authenticate each supplied case,
source, component and file digest. The function performs no file access and
does not validate U1 intake, baseline approval, provenance, independent grading,
packaged artifact use or runtime execution; matching facts alone do not accept
the U2 package or authorize any release.
It checks the supplied schema against a pinned canonical v1 digest; intentional
schema changes require a corresponding pin update and compatibility review.

## Evaluation Report v1 weakness gates

A `weakness:N` gate identifies the Nth high or critical weakness, counted after
filtering out lower severities. Calculation and validation use this existing v1
convention. Older calculations that used the original unfiltered row position can
produce invalid mixed-severity reports. Preserve historical evidence and decisions;
if such a report must be used again, investigate and recalculate a new report from
its original inputs and evidence, checking any explicitly supplied blocking gates.
Do not silently rewrite old receipts or infer a new acceptance verdict.

## Commands

- `python scripts/eval/validate_isolation.py`
- `python scripts/eval/validate_isolation.py --artifact <built-lab-dir>`
- `python -m unittest discover -s scripts/eval/tests -p 'test_*.py'`
- `python scripts/eval/campaign.py validate`
- `python scripts/eval/campaign.py prepare --output .tmp/runtime-campaign-r16`
- `python scripts/eval/campaign.py queue --include-supplemental`
- `python scripts/eval/campaign.py validate-evidence`
- `python scripts/eval/receipt.py validate evals/results/<record>.json`
- `python scripts/eval/role_decision_record.py validate`

Provider/runtime execution remains external to the offline harness. Exact-version smoke requires independently observed package release/source/payload/component identity; values copied from the lock are not evidence. A routing mismatch may be archived as `FAIL` or `REVIEW_REQUIRED`, but it blocks `PASS`. Offline synthetic regressions are not runtime evidence.

## One-command local preflight (ENG-08)

Run `python scripts/eval/local_preflight.py --output .tmp/offline-eval-preflight.json`
from a checked-out repository. It calls the existing isolation, natural-routing
fixture and test-case-schema validators, and writes a deterministic JSON result.
The command is repeatable and invokes **no model, browser or external action**.
`overall_status: PASS` means only that those static gates passed. Every result
explicitly retains `runtime_case_execution: NOT_RUN` and
`runtime_compatibility: NOT_VERIFIED`. It is **not** a replacement for a
model-executed campaign receipt or the external Desktop/browser runner.
