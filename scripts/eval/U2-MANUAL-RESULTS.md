# U2: compare manually supplied results

Run `python -m scripts.eval.u2_manual_results --job /private/job.json --evidence-dir /private/empty-output`.
The output directory must already exist, be empty, and be private. Return code
`0` means the submitted values are sufficiently consistent for **human review**;
it is not a recommendation to publish, authorization, or proof that a model executed. Return code
`1` means `BLOCKED` or `CANNOT_ASSESS`. A `report.json` is written when the output
directory can be safely reserved. `baseline.report.json` and
`candidate.report.json` use the existing Evaluation Report v1 contract; its
calculated scores come from submitted assertion grades, not a submitted total.

All inputs and the raw evidence copies in the output directory are **private**.
Before sharing, publish only a separately reviewed summary with statuses and
non-sensitive hashes. Do not publish raw receipts, responses, prompts, rubric
contents, reviewer details, credentials or other sensitive material.

## Job shape

The job is one JSON object. Use exact source revisions and identity pins from
your own reviewed evidence; the placeholders below are explanatory, not real
approved values. Archives in `external_evidence` are base64-encoded ZIP bytes.
For `OWN`, an empty `external_evidence` and pin map may be sufficient if the
registry and complete snapshot establish the source. Imported, extended, and
composed sources additionally require their existing intake/adaptation evidence
and complete component lineage; see `scripts/security/u2_lineage.py` and its
tests. Pins establish consistency with supplied evidence, not its authenticity.

```json
{
  "schema_version": 1,
  "backend": "manual-submission-v1",
  "baseline": {"snapshot_root": "/private/base-checkout", "source_revision": "<40-lowercase-hex>", "root_source": "skills/example/SKILL.md", "registry_sha256": "<64-lowercase-hex>", "external_evidence": {}, "external_evidence_pins": {}},
  "candidate": {"snapshot_root": "/private/candidate-checkout", "source_revision": "<40-lowercase-hex>", "root_source": "skills/example/SKILL.md", "registry_sha256": "<64-lowercase-hex>", "external_evidence": {}, "external_evidence_pins": {}},
  "accepted_baseline": {"kind": "accepted_baseline", "source_revision": "<baseline-revision>", "root_source": "skills/example/SKILL.md", "registry_sha256": "<baseline-registry-hash>", "reviewer": "<reviewer-reference>"},
  "accepted_baseline_sha256": "<canonical-object-hash>",
  "candidate_review": {"kind": "candidate_review", "source_revision": "<candidate-revision>", "root_source": "skills/example/SKILL.md", "registry_sha256": "<candidate-registry-hash>", "reviewer": "<reviewer-reference>", "license_decision": "APPROVED", "security_decision": "APPROVED"},
  "candidate_review_sha256": "<canonical-object-hash>",
  "plan": {
    "evalset": {"id": "example-suite", "version": "1"},
    "profile": {"profile_id": "example", "version": "1", "calibration_status": "VALIDATED", "dimensions": [{"name": "quality", "weight": 100, "critical": true}], "excluded_dimensions": [], "thresholds": {"pass_minimum": 8.5, "critical_dimension_minimum": 7, "reject_below": 5}},
    "grader_identity": "<grader-reference>", "grader_sha256": "<grader-64-hex>",
    "runtime": {"provider": "<provider>", "model_id": "<model>", "tool_identity": ["<tool-set-reference>"]},
    "cases": [{"case_id": "case-1", "input_sha256": "<input-64-hex>", "fixture_sha256": "<fixture-64-hex>", "rubric_sha256": "<rubric-64-hex>"}],
    "assertions": [{"id": "assertion-1", "case_id": "case-1", "dimension": "quality", "required": true, "importance": 1, "blocking_gate": true}]
  },
  "plan_sha256": "<canonical-plan-object-hash>",
  "evidence_root": "/private/existing-receipts",
  "submissions": {
    "baseline": {"source_revision": "<baseline-revision>", "plan_sha256": "<canonical-plan-object-hash>", "runtime": {"provider": "<provider>", "model_id": "<model>", "tool_identity": ["<tool-set-reference>"]}, "case_results": [{"case_id": "case-1", "input_sha256": "<input-64-hex>", "fixture_sha256": "<fixture-64-hex>", "rubric_sha256": "<rubric-64-hex>", "execution_state": "executed", "grades": [{"id": "assertion-1", "grade": 1}], "evidence": [{"path": "baseline-receipt.json", "sha256": "<receipt-64-hex>"}]}]},
    "candidate": {"source_revision": "<candidate-revision>", "plan_sha256": "<canonical-plan-object-hash>", "runtime": {"provider": "<provider>", "model_id": "<model>", "tool_identity": ["<tool-set-reference>"]}, "case_results": [{"case_id": "case-1", "input_sha256": "<input-64-hex>", "fixture_sha256": "<fixture-64-hex>", "rubric_sha256": "<rubric-64-hex>", "execution_state": "executed", "grades": [{"id": "assertion-1", "grade": 1}], "evidence": [{"path": "candidate-receipt.json", "sha256": "<receipt-64-hex>"}]}]}
  }
}
```

Calculate each canonical object hash using the repository's existing
`scripts.security.external_skill_intake.canonical_digest(object)`. Receipt
hashes are SHA-256 of exact file bytes. Receipt paths are single filenames under
`evidence_root`, not absolute paths, symlinks or `..`; files must be nonempty
and are bounded to 5 MiB.
The plan fixes the case inputs, fixtures, rubrics, grader, evaluation profile,
runtime and assertion identities. Every submission repeats the same case hashes
and the exact plan hash. Each assertion grade is `0`, `0.5` or `1`; importance
is `1`, `2` or `4`. Empty/missing cases, evidence, unknown runtime, different
runtime or changed pins prevent a comparable result. Each case must have at
least one required assertion. Any observed assertion regression, a failed
required or blocking assertion, or a rejected or missing license/security
decision blocks review.
An uncalibrated profile cannot produce a comparable final score.

Review records, the runtime, cases and individual grades are statements by the
caller. Matching hashes do not authenticate the reviewer or establish actual
execution, independence, test environment, permission to promote, or source
approval. The result always remains `NOT_AUTHORIZED` and reports
`runtime_attestation`, `model_attestation`, and `evaluator_independence` as
`UNKNOWN`. Before any update, an authorized reviewer must separately assess the
actual evidence and required controls. `review_evidence_authentication` is
`NOT_VERIFIED` even when the caller says both controls are approved.
