# Reviewed model routing (#68) and multi-project release train (#69)

Both modules are local planning/evidence foundations. They make no provider/API calls, install no tools, perform no external communication, execute no model, modify no immutable task profile, merge no branch, deploy nothing, and do not execute a rollback. A local reviewed receipt is not authenticated model access, budget admission, runner authority or production approval. Existing team permissions, queue/runtime authorization, budgets and proof fencing remain mandatory when integrating a real operation. Do not expose a mutation or a multi-project response to an unscoped legacy route.

## #68 Exact routing policy

A reviewed policy has schema 1, exact project ID and scope token, task role, list of required known adapter capabilities (must include start), optional maximum estimated USD micros (integer, never floats), explicit allow_unknown_cost boolean and an ordered list of candidates. Candidate has key, explicit provider/model/effort/role profile (validated by existing providers.validate_profile; no free options), billing_mode (metered_api, subscription, unknown), and cost_quote (null, or a separately reviewed metered estimate with positive estimated_cost_usd_micros, source_sha256, observed_at and expires_at UTC integers). Never use local_no_api for a model route just because a subscription includes credits. A quote is operator-supplied provisional estimate, not authenticated provider billing or hard spend control. Do not backfill unknown costs with current prices, infer model cost from token usage, or conflate subscriptions and per-request spend. Provider adapter capability/PATH presence is observed from existing providers.availability; authorization, account/model access and model quality itself remain unverified. Unknown capability names fail closed. Adapters whose execution is not enabled cannot be selected as if installed/working.

Example structure (synthetic identifiers and estimate; not current vendor pricing):

    {
      'schema': 1, 'project_id': 12, 'scope_token': '<exact existing registration>',
      'role': 'implementer', 'required_capabilities': ['start', 'normalized_events'],
      'max_estimated_cost_usd_micros': 250, 'allow_unknown_cost': False,
      'candidates': [
        {'key': 'primary',
         'profile': {'provider': 'codex', 'model': 'fixture-model', 'effort': 'medium',
                     'role': 'implementer', 'options': {}},
         'billing_mode': 'metered_api',
         'cost_quote': {'estimated_cost_usd_micros': 100, 'source_sha256': '<64 lowercase hex>',
                        'observed_at': 100, 'expires_at': 200}}
      ]
    }

policy_digest(policy) validates and hashes the canonical immutable policy. record_policy(conn,policy,reviewed_digest,allow_record=True) is a trusted local explicit review recording operation, not a selection/action. Different revisions are immutable. Raw project token is omitted from policy storage and projections; exact current selected token is needed to reconstruct and verify the digest.

Read surfaces for selected project only:

- list_policies(conn,project_id,scope_token,limit=100) returns scoped revision summaries.
- inspect_policy(conn,project_id,scope_token,policy_digest,now=None) evaluates capability presence, estimate expiry and monetary policy without task mutation.
- inspect_route(conn,project_id,scope_token,policy_digest,task_id,job_id=None,now=None) binds exact current task role/profile/context digest and optional scoped durable job/generation/reviewed digest. A queued job's current durable manifest must still match. No task body, command, secret, env or worktree path is exposed; profiles use providers.public_profile, and task context only through a digest.
- review_route(conn,project_id,scope_token,policy_digest,task_id,candidate_key=...,reviewed_inspection_digest=...,allow_review=True,confirm_higher_cost=False,confirm_unknown_cost=False,job_id=None) reevaluates the exact context and requires the explicit candidate. Higher estimate than primary requires separate confirmation. Candidate or baseline unknown/noncomparable requires separate unknown-cost confirmation. Unknown cost is never eligible when a monetary cap exists or policy disallows unknowns. Unavailable capability/adapter/executable and over-cap estimates block selection. Expired/future quotes are unknown. No candidate, even cheaper, is selected as an automatic fallback.

A reviewed choice returns the exact normalized provider profile and the budget contract fields billing_mode and estimated_cost_usd_micros, with requires_budget_admission and requires_runtime_authorization set. It does not reserve anything, submit/claim a job, change a model, or overwrite the immutable mission provider profile. If the chosen profile differs, create a separately reviewed new task/profile and queue manifest. Compatible existing-task metadata means only that the exact declared profile and queued context match; the actual current lease, signed runtime/owned executable, credentials and budget gates still have to pass. Provider/account access is not inferred from PATH or model string. Cost confirmation is explicit trusted operator input for this local plan, not authority to charge money or a remote API parameter.

## #69 Exact release graph

Each immutable release graph has schema 1, release_key, and an array of uniquely keyed project nodes. Each node has project_id, scope_token, candidate_sha and rollback_sha (exact distinct full local Git commit IDs in the same registered repository; rollback must be an ancestor), depends_on (explicit node keys), and one or more proof requirements. Each proof has task_id, attempt_id, evidence_digest (exact reviewed digest, or null while unpinned), and require_human_acceptance boolean. Bounds: at most 96 projects, 2048 edges and 768 proof references total, at most 64 per node. Duplicate projects/keys, invalid dependency keys, self-edges and cycles are rejected. The schema contains no URL, remote deployment command, arbitrary shell, environment variables, credentials or rollback script.

Pin exact proof references with pin_proof(conn,project_id,scope_token,task_id,attempt_id,candidate_sha,require_human_acceptance=False). The function checks the existing mission proof is current, passing, nonempty declared checks match canonical evidence, attempt and exact checkpoint match candidate SHA, worktree is still the actual registered isolated branch/clean Git object layout using existing proof verifier metadata gate (no check execution), parent task proofs and existing cross-repository planner receipts still current. Work-plan scope/digest and required acceptance policy are bound; an explicitly required current human acceptance uses existing review queue provenance and exact state/decision digest, separate from test proof. Human acceptance here is local recorded operator evidence, not proof of authenticated distinct humans. Stored check results and command plans are only hashed, not exposed to the release list. If the attempt's worktree was removed, switched, dirty or belongs to another repository, the gate is blocked instead of inferring proof. A later successful proof or changed evidence needs a new reviewed pin; null evidence digest is a planned/blocked gate, not a wildcard.

Each record pins the registered repository incarnation, candidate tree and rollback tree, using existing bounded read-only Git metadata helpers (no checkout, external protocol, lazy fetch, hooks or repo commands). It verifies rollback is an available distinct ancestor of candidate; this is a pinned rollback target, **not** evidence it was formerly deployed or that data/schema rollback is safe. Repository/registration drift, missing Git object, or changed pin blocks release. This does not inspect or run a real deployment.

    manifest = {
      'schema': 1, 'release_key': 'fixture-release',
      'nodes': [
        {'key': 'api', 'project_id': api_id, 'scope_token': api_scope,
         'candidate_sha': api_commit, 'rollback_sha': api_previous,
         'depends_on': [],
         'proofs': [{'task_id': api_task, 'attempt_id': api_attempt,
                     'evidence_digest': api_pin['evidence_digest'],
                     'require_human_acceptance': True}]},
        {'key': 'web', 'project_id': web_id, 'scope_token': web_scope,
         'candidate_sha': web_commit, 'rollback_sha': web_previous,
         'depends_on': ['api'],
         'proofs': [{'task_id': web_task, 'attempt_id': web_attempt,
                     'evidence_digest': web_pin['evidence_digest'],
                     'require_human_acceptance': False}]}
      ]
    }

release_digest(manifest) hashes normalized exact project registrations (scope-token digests), nodes, dependencies and proof requirements. record_release(conn,manifest,reviewed_digest,allow_record=True) records only explicit reviewed graph; storage/index and record pins are immutable. No raw scope token is stored; no repository path is returned. list_releases(conn,project_id,scope_token,limit=100) uses an exact project scope index and returns only selected project node metadata, never other project IDs/proofs/keys. Full inspect_release(conn,release_digest,scopes=[{'project_id':...,'scope_token':...},...]) requires **all** exact graph scopes; a trusted authenticated integration must separately authorize each selected project before use. It recomputes local source and proof gates in topological order, requires every cross-project parent receipt to correspond to an explicit ancestor node at the exact parent checkpoint, propagates blocked upstream nodes. States are blocked and ready_for_review of the explicitly selected required evidence, not released or safe for production. A candidate may have other unlisted project concerns; this graph does not claim whole-project completeness.

review_release(conn,release_digest,scopes,reviewed_inspection_digest,allow_review=True) recomputes the exact inspection digest and refuses stale or blocked graph. The immutable review receipt is metadata only (execution_authority=False). It does not deploy/merge, create approval envelopes, modify repo refs, mutate existing tasks or run rollback. A future real release operation must independently revalidate the exact graph, scope, current proof, repository and authority immediately before deployment; explicit release and rollback procedures, backups, permissions and external environment checks remain separate. No stage is automatically run based on graph readiness.

## Verification

    python3 -m unittest discover -s tests -p test_model_routing.py -v
    python3 -m unittest discover -s tests -p test_release_graph.py -v

Routing tests use SQLite and declared adapter metadata with synthetic local PATH observation; no provider executable/probe, authentication, payment or model call. Cover exact profile/job/digest and project rebind, unknown/expired or high estimate, strict options/capabilities, unsupported adapters, capability drift and explicit fallback review. Release tests use disposable real Git repositories/isolated worktrees, actual trusted unittest fixture verification and existing planner cross-project receipt/human gate. Cover cycle/unknown dependency, wrong project proof/rollback, exact current proof hash, graph scope isolation, missing/dirty/rebound proof, blocked downstream and stale review, valid topo graph without merge/deploy. No real provider model, external release endpoint, billing, production merge, or rollback was exercised.
