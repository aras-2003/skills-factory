# Local TEST Lab restore

This command restores the **exact supplied Lab ZIP and manifest** to a new,
private local TEST channel. It does not update a hosted Site, Desktop, Web,
mobile or production deployment. It never executes code from the ZIP. The
caller-supplied acceptance record and hashes establish consistency only; they
do not authenticate an approver or authorize a release.

Use a private parent directory owned by the current user, inaccessible to
group and other users. Select a channel path that does not yet exist. Use the
same local checkout and Python environment that can run the repository's MCP
stdio tests. Inputs must be regular files, not symlinks. The archive is a Lab
ZIP with `release-manifest.json` at its root, identical byte-for-byte to the
separate manifest. The accepted record is a JSON object with exactly:

```json
{
  "source_revision": "<full lowercase 40-character Git SHA>",
  "release_id": "<exact release ID from manifest>",
  "channel": "lab",
  "payload_sha256": "<payload_content_sha256 from manifest>",
  "archive_sha256": "<SHA-256 of exact ZIP bytes>",
  "manifest_sha256": "<SHA-256 of exact manifest bytes>",
  "acceptance_reference": "<caller-supplied review reference>"
}
```

Create the test channel from the currently installed test candidate, inspect it,
restore the prior accepted artifact, and inspect again. Replace each angle
bracket with the corresponding local value. These operations only affect the new
private local channel directory.

```sh
python -m scripts.release.u3_test_rollback init --channel <private-parent>/test-lab --archive <candidate.zip> --manifest <candidate-manifest.json> --accepted <candidate-record.json>
python -m scripts.release.u3_test_rollback observe --channel <private-parent>/test-lab --skill-name <changed-skill> --stable-skill-name <unchanged-skill> --stale-revision <prior-source-sha>
python -m scripts.release.u3_test_rollback restore --channel <private-parent>/test-lab --archive <accepted.zip> --manifest <accepted-manifest.json> --accepted <accepted-record.json> --expected-current <candidate-archive-sha256>
python -m scripts.release.u3_test_rollback observe --channel <private-parent>/test-lab --skill-name <changed-skill> --stable-skill-name <unchanged-skill> --stale-revision <candidate-source-sha>
python -m scripts.release.u3_test_rollback status --channel <private-parent>/test-lab
```

`ACTIVATED_UNVERIFIED` means that the local pointer changed but no successful
MCP observation has verified the selected bytes. `VERIFIED` is limited to the
local channel readback and pinned MCP tool calls, not model reasoning,
publisher identity or approval. Check `previous_channel_status` and
`stable_skill_unchanged`; a missing or differently scoped before observation cannot prove
the full round trip. Other channels remain `UNVERIFIED`. An interruption before
the pointer switch keeps the previous pointer; interruption after the switch
leaves `ACTIVATED_UNVERIFIED` and can be followed by `observe`. If the selected
artifact, old state or evidence cannot be validated, stop and inspect locally.
The channel uses a locked atomic pointer replacement; it does not claim full
recovery from power loss or a hostile concurrent owner. Its extracted files use
private local permissions while the original ZIP and separate manifest retain
their exact supplied bytes.
Only publish sanitized identities and results; do not publish raw skills,
prompts, outputs or private review records.
