# Local marketplace and native workflow builder (#74)

Implemented local, data-only foundations: actual scoped metadata from extension SDK and community package registries; interactive native template DAG editor with typed inputs, explicit capabilities, package reference pins, validation and review candidate digest. An authenticated trusted local coordinator can persist/revoke exact reviewed workflow **metadata**, never execution authority. No remote marketplace, downloads, arbitrary plug-ins, script/command/model execution, install, scheduler, provider, network capability, external content, automatic package activation or third-party publisher authentication. No claims of completed workflow runs.

## Try a workflow safely

Open **Workflow builder**, choose your project, then expand **Import, preview or schedule**.

- **Preview steps** groups the draft into stages. You can inspect the order without running any commands.
- **Import JSON** checks a copied workflow against this project. Select **Load as unsaved draft** to edit it. Use **Review draft** and **Save draft** to keep it. Reopen the saved draft if another tab changed it first.
- **Schedules** uses existing single-project mission plans. A visual draft alone cannot be scheduled. Choose a plan, name the schedule and check the next UTC time. **Save disabled schedule** records the setting locally. It does not install a system job, start a worker or enable a schedule.

## Marketplace and native data shapes

`workflow_builder.marketplace(conn, project_id, scope_token)` reads `extension_sdk.list_reviews` and `community_registry.list_packages` using the current registered project scope within one consistent local read transaction. No raw bundle/source content or external URLs, no network, no default store, no migration on empty catalogue. Returns `project_id`, `extensions`, `community`, `native_templates`, `operations`, `registry_limit`, `execution_authorized:false`, `mode:'local-metadata-only'`. Each package record identifies actual namespace/version, review state, declared capabilities, manifest digest/revision, eligibility and exact `pin` if attachable. Extension records are **recorded reviews only** (current bundle not re-inspected), publisher unverified. Community package integrity verified under registry contract, active+compatible review only; publisher unverified. Ineligible, revoked, staged, incompatible or unsupported capability records are shown honestly, not selectable. No full community package text, no URL or package code is interpreted by the editor.

`agenthq.native-workflow/v1` strict JSON shape:

```json
{
  "schema":"agenthq.native-workflow/v1",
  "name":"project-readiness",
  "nodes":[
    {"id":"inspect","kind":"project.counts","label":"Inspect project tasks","params":{"section":"tasks"},"capabilities":["metadata:read"]},
    {"id":"review","kind":"review","label":"Review readiness","params":{},"capabilities":[]}
  ],
  "edges":[{"from":"inspect","to":"review"}],
  "packages":[]
}
```

Closed `operations()` catalogue: checklist, human review and handoff note (no operation params/capabilities); `project.counts` (typed section tasks/missions/attempts), `artifact.inspect` (exact SHA256), `snapshot.describe` (full Git OID), `workflow.inspect` (exact workflow SHA256). Those last four use the native extension SDK metadata signatures. They are **descriptions only**, not a callable dispatch table. Strict fields/IDs, safe bounded display labels, exact params and derived capabilities, 1–24 nodes, <=64 edges, <=16 package references, 64 KiB canonical JSON. Duplicate nodes/edges/packages, unknown/extra fields or arbitrary command/script kinds, missing dependencies, self edges and cycles rejected. Duplicate JSON keys, floats/nonfinite values and oversized integers rejected. Sort canonical nodes/edges/packages, deterministic topology/levels, explicit capability union. Valid graph does not mean a task ran.

An optional package reference is exact `source` (`extension`/`community`), `id` (extension namespace ID or community `kind:namespace/id`), `version`, `manifest_digest`, `revision`, `head_revision` (community active pointer, otherwise null), sorted `capabilities`, sorted `tools` (extension selected tool labels, community []). Pins copied from actual scoped catalogue, not supplied as arbitrary permission. Only four native read/inspect capability declarations are accepted. `fixture:write`, `workspace:read`, arbitrary plugin or other wider permissions are blocked for template attachment. A pin is evidence of current local review metadata, not an instruction, installed plugin, invocation, external publisher identity or delegated authority. A graph may contain several unrelated DAG roots; no implicit dependencies added beyond explicit edges.

## Review, revision and revocation boundary

`validate_workflow(workflow)` is pure shape+topology validation. `review_workflow(conn, project_id, scope_token, workflow)` reads current project and registries; every pin must exactly match currently reviewed/eligible package identity, version, manifest digest, selected tools, declared capabilities, current review/head revision. Returns canonical workflow, topology levels/order, declared capability union, `review_digest` bound to exact project scope/workspace store identity, current native contract, normalized DAG and pins, `expected_revision`, state `review-candidate`, `saved:false`, `executed:false`, `execution_authorized:false`. No mutation, migration, automatic approval or grant. The browser uses this review before its separate, explicit project-draft save.

`approve_workflow(..., reviewed_digest=..., expected_revision=..., allow_owner=True)` is restricted to an already authenticated trusted local coordinator after the owner has reviewed the exact graph, metadata pins and declared capability set; the boolean is an explicit gate, **not authentication**. In an independent SQLite writer transaction revalidates exact current scope, pins and digest, CAS expected record revision; persists only reviewed metadata. No runtime effects or package installation. It is not exposed by the UI. Reordered semantically same graph yields same digest; changed graph, registry revision/capability or stale expected record revision fails closed. Concurrent duplicate acceptance can succeed once only; new approval requires a fresh review after each revision. `status(conn, project_id, scope_token, name)` returns current reviewed/revoked/stale-store/stale-review/stale-dependency-or-review state. Changed/revoked extension, changed selected permissions, deactivated/revoked or new head community package invalidate a reviewed workflow, never re-authorize it automatically. `revoke_workflow(..., expected_revision=..., allow_owner=True)` explicitly increments revision and revokes metadata; a fresh independent local review is required for subsequent new revision. Store limit 128 workflow names per scope.

Additive schema marker `workflow-builder/1`, table `workflow_builder_reviews` (scope/store digests, normalized declared graph and pins, review digest, revision/state/timestamp only). No secret, raw imported source or executable artifact. `quarantine_after_restore_in_transaction(conn)` revokes inherited reviews and increments revisions inside caller restore transaction (no commit); return count. Mismatched marker or table fails closed. Independently, different copied workspace path/device/inode renders old saved review stale-store. Self-host restore must integrate this hook when marker/table present, before activation. Neither review nor restored copy provides runtime authority.

## Editor UI and integration contract

`agenthq/dashboard/workflow-builder.js` defines `WorkflowBuilder()` / `<hq-workflow-builder>`. Load the scoped CSS/JS after shared shell, locally bundled Phosphor Bold icons and project picker. Root integration adds an allowlisted route and two read-only POST actions and one explicit local draft write via `/api/action`:

- `{action:'workflow_marketplace', project_id, project_token}` → `marketplace` (includes `saved_draft`, or `null`)
- `{action:'workflow_review', project_id, project_token, workflow}` → `review_workflow`

- `{action:'workflow_save_draft', project_id, project_token, workflow, expected_revision, reviewed_digest}` → `save_draft` on the loopback dashboard only; no team/private API write route.

**Save and reopen.** Each registered project has one editable SQLite draft. After **Review draft**, **Save draft** persists the editable graph, not an approval. On reopening that project the editor loads its graph, edges and package references. **Reopen saved** discards unsaved changes only after confirmation; **Copy JSON** exports another version. Saving a differently named draft over an existing one asks for confirmation. Save validates the exact graph, scope, store identity and current package pins again; the draft revision is compared within the same writer transaction. A stale tab cannot silently replace newer changes. Local backup/restore retains editing content; review must be repeated against the restored store before saving. Saving does not change an existing owner approval, authorize a run, install a package, or store credentials. There is no autosave, multi-user authentication in this loopback route, or multi-draft history.

No execute, install, publish or persist approval route. The user selects a registered project; actual package data from its scoped registry, built-in example templates explicitly labeled. Graph edits remain in memory until explicitly saved: load template/new draft, change workflow name, add/remove native steps, select node, edit label and typed native params, toggle dependency edges, rejected cycle, attach/remove metadata reference, refresh current catalogue, copy JSON with text fallback, request real server review digest; edits and project changes invalidate candidate review. Clipboard fallback and delayed asynchronous review/copy completions are fenced by project generation, scope, edit revision and operation sequence; no prior-project export text can appear after a switch. SVG paths are numeric geometry from local DOM layout only; all graph labels, package names, source data and review text use inert `textContent`/DOM attributes, no raw content HTML/URL, no script evaluation. No persistent browser draft storage. A saved draft belongs to the selected project in its local database; no data leaves the loopback server. Both themes, desktop/tablet/mobile, 44px mobile controls and no document horizontal overflow. Saved approval/lifecycle operations stay in trusted local API until actual authenticated UI review workflow is integrated; no fake install/run controls or remote discovery.

## Verification

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_workflow_builder.py -v` actual disposable extension and community fixtures (their real review/activate/revoke APIs), no synthetic source execution, typed graph/edge/capability/injection/size checks, CAS and concurrent review, stale permission/revocation/head/store/project, copied-DB restore quarantine. No user data or external requests.
- `PLAYWRIGHT_MODULE=/path/to/playwright node tests/workflow_builder_browser.cjs` starts its own temporary localhost-only real metadata/review API and actual editor assets; Chromium/WebKit, 320/390/768/1440, light/dark. Graph editing, safe SVG, attach/remove/current project, cycle guard, real digest, review invalidation, copy JSON, responsive/accessibility geometry. Optional `WORKFLOW_SCREENSHOTS=/private/tmp/...` existing directory for PNGs. Fixture has no write/execution API, packages are synthetic and explicitly labeled. This verifies local foundation, not a fully authenticated marketplace or remote workflow engine.

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_workflow_drafts.py' -v` covers scope isolation, stale/invalid changes, separate connection reopen and restored database review invalidation.
- `PLAYWRIGHT_MODULE=/path/to/playwright node tests/workflow_drafts_browser.cjs` runs the actual packaged dashboard at `/#workflow-builder` and its production HTTP handler with a disposable database/HOME. Chromium and WebKit on mobile/desktop edit dependencies, save, reload, review, detect a stale tab and switch projects.
