# Reviewed plans · objective → DAG → proof

A plan is a local, immutable manifest, not an instruction to an AI service. Write the task decomposition yourself or ask your existing assistant to produce JSON for your review. **No planning model call, credentials, billing, fetch, push, or deployment is performed.**

Each step is an ordinary Agent HQ mission task, with one lease, bounded attempts, independent verification and exact checkpoint history. Each repository gets its own mission and pinned Git base. The dashboard shows an objective, dependency stages, repository hashes and milestone progress. Select a node to open the existing attempt inspector; the browser cannot execute or publish a plan.

A manifest uses real registered project IDs + scope tokens from your local project picker and full commit hashes (replace the illustrative values):

```json
{
  "schema": 1,
  "objective": "Prepare an API change and its consumer",
  "repositories": [
    {"key":"api","project_id":1,"scope_token":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","base_sha":"1111111111111111111111111111111111111111"},
    {"key":"web","project_id":2,"scope_token":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","base_sha":"2222222222222222222222222222222222222222"}
  ],
  "tasks": [
    {"key":"contract","repository":"api","title":"Update contract","max_attempts":2,
     "body":"Implement the reviewed interface; use existing contract tests.",
     "checks":[{"argv":["python3","-m","unittest","discover"],"timeout":60}]},
    {"key":"consumer","repository":"web","title":"Update consumer","depends_on":["contract"],
     "checks":[{"argv":["git","diff","--check"]}],"max_attempts":2}
  ],
  "milestones":[{"key":"candidate","title":"Candidate tests","nodes":["contract","consumer"]}]
}
```

Project registration must already exist. IDs alone are not permissions and the scope token fences stale registrations; the manifest is local private work. Do not write credentials or personal data in objectives, bodies or check arguments. Up to 16 distinct Git stores, 128 tasks, 16 check commands per task. Optional task `require_acceptance: true` requires a separate current human acceptance record before any descendant can claim work; absent approval or unavailable review tools leaves it blocked. Default false preserves ordinary mission behavior.

```sh
agent-hq plan validate reviewed.json
# Read the normalized graph and its full SHA-256 digest, then explicitly import:
agent-hq plan apply reviewed.json --reviewed-digest DIGEST --allow-create
agent-hq plan inspect PLAN_ID
agent-hq plan run PLAN_ID --reviewed-digest DIGEST \
  --worktree-root /absolute/outside-all-repositories \
  --workers 2 --max-launches 8 --timeout 1200 \
  --allow-execute --allow-verify --allow-repair
```

The digest is deterministic, including scope and acceptance policy. Reimport of the same manifest returns the original immutable plan. A changed graph creates a new plan; it cannot change the prior queue or rewrite its proof.

Execution is separately authorized. Omit `--allow-verify` to stop at review. Omit `--allow-repair` to stop after failed proof. Automatic repair only requeues a failed check on the current attempt launched by this supervisor, with a retained checkpoint, while both launch and per-task attempt budgets remain. It does not retry missing tools, credential failures, interrupted or externally claimed attempts. Ctrl+C/SIGTERM cooperatively stops owned children. A separate operator may run or review work using normal mission commands; the same atomic claim, DAG readiness and required human gate apply. No repair, passing checks or human acceptance causes a merge or release.

Within one repository, dependencies are inherited in the isolated attempt by the existing local runner. Across repositories there is **no Git merge, fetch, data copy or checkout**: the consumer gets a structured receipt containing the verified upstream task/attempt, repository ID and exact commit. The runner validates that upstream worktree and proof, and the checker re-observes the checkpoint before and after acceptance tests. This is a dependency observation, not an end-to-end integration guarantee. An external worktree that no longer matches fails closed. To actually execute an integration check, define and authorize the relevant project's trusted checks.

Milestone verification is counted from independent proof. Human acceptance is a separate optional gate. Synthetic integration tests use disposable local repositories, a deterministic CLI fixture and real tests, not live model calls. Agent HQ remains a local control plane, not an OS sandbox.
