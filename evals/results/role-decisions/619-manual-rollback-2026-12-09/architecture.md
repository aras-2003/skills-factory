# Issue #619: manual comparison and TEST rollback architecture

Baseline: f10253eaadc6f130ed5997a39d43ff6921482fd7. A3 COMPOSE, Architect invoked before implementation.

Reuse lineage verification, the v1 evaluation calculator and existing receipt contract. Compare manually submitted evidence under pinned cases, assertions, profile, grader and runtime; never treat matching unknown runtime values as verified. Missing evidence is unassessable; regression or rejected mandatory review blocks recommendation. Manual submission and unauthenticated pins do not authorize deployment.

For rollback, validate an accepted immutable archive and manifest independently, stage into a private TEST Lab, retain the previous package, and atomically switch only after expected-current and digest checks. A switch is unverified until readback. Exercise the local MCP consumer before and after without executing code from the archive. Other channels require observed evidence or remain unverified. Existing Site preflight alone does not perform rollback.

No receipt schema, registry or hosted runtime migration is planned. Revert the new CLI or restore the previous verified TEST pointer; no production action is implied. Required independent review covers lineage, trust boundaries, interruption, filesystem confinement and consumer regression.
