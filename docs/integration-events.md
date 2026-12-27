# Local interoperable delivery receipts (P3 #70)

This explicit CLI imports a bounded local **fixture** using provider-specific structures. It is not a webhook listener, OAuth registration, remote API connection, provider signature validator, or independent CI proof. No provider credentials or external endpoint are needed. GitHub `issues`, `workflow_run`, `check_run`, GitLab `issue`, `pipeline`, and Linear `Issue` create/update events are recognized with an exact reviewed repository/organization, opaque delivery identifier and typed event/commit state. Unsupported/ambiguous statuses (including skipped/neutral CI) fail closed instead of being called passed. Raw descriptions, profiles, URLs and payload bodies are not retained.

Official format references: [GitHub webhook payloads](https://docs.github.com/en/webhooks/webhook-events-and-payloads), [GitLab webhook events](https://docs.gitlab.com/user/project/integrations/webhook_events/), [Linear webhooks](https://linear.app/developers/webhooks). Fixtures use only the subset listed above, not every provider event.

```sh
python3 -m agenthq.integration_events --db /absolute/private/hq.db --project-id 1 --project-token TOKEN preview --provider github --event workflow_run --source owner/repo --delivery-id fixture-1 --fixture /absolute/private/synthetic.json
# Inspect the exact preview digest. Import only the identical reviewed input.
python3 -m agenthq.integration_events --db /absolute/private/hq.db --project-id 1 --project-token TOKEN import --provider github --event workflow_run --source owner/repo --delivery-id fixture-1 --fixture /absolute/private/synthetic.json --review-digest REVIEWED_DIGEST --approve
python3 -m agenthq.integration_events --db /absolute/private/hq.db --project-id 1 --project-token TOKEN list
```

The preview digest binds the source, project registration, exact raw-byte SHA-256, delivery ID and safe normalized metadata. Import commits an exact receipt, the existing provider bridge and a scoped audit event in one SQLite transaction. Repeating identical input returns the same receipt; changing bytes under the same delivery ID is denied. Issue delivery creates a **local staged reference** only; a separately reviewed existing issue-import command can create a task. CI records are operator-imported exact-SHA observations independent of local proof. No task, model, Git write, merge or deployment automatically follows an event. History is nonauthoritative; if backed up, the same receipt remains history and is never a license to replay external work.

Tests: `python3 -m unittest discover -s tests -p test_integration_events.py -v`, together with the existing `test_collab.py`. Real local SQLite transaction and audit, duplicate input, changed bytes, cross-scope/source, ambiguous CI, rollback and receipt tampering are covered. Actual provider event authenticity, live subscription, external read/write and network transport remain unverified. The existing separate read-only provider connector in `docs/collaboration.md` requires an explicitly authorized token; no external action is performed by this adapter.
