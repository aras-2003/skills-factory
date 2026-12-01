# Direct App Server termination observation

The executor's unsigned original receipt is retained privately; its SHA-256 is `3b68766c8c4a41b9ad9f07d34fe2ae3344122ea753975565897c5db125668557`. It reports a correlated ready event, terminate response, and final original `command/exec` response with exit code 137. Candidate `0a631b80c5fe5dee8b9024ef7aa14c49bb3a5425` is the tested checkout, not a claim about a deployed runtime.

Independent review: **PARTIAL**. The harness observes App Server exit but does not independently establish that every descendant terminated. Its generic pass predicate would accept a missing exit code; the observed receipt does contain 137, but the harness needs a fail-closed correction and reviewed rerun. Response shape and split/late output also need stricter checks. This is a direct local App Server test without a model, not native child termination, per-role ACL enforcement, approval nontransfer, or production acceptance. Those gates remain NOT_RUN/BLOCKED.
