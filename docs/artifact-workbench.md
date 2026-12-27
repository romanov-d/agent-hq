# Committed visual artifacts and evidence-linked architecture (#64/#65)

Local foundations for owner-reviewed repository inspection. No external service, script execution, browser renderer dependency, network fetch, SVG payload, downloaded asset or remote editor. The local dashboard supports a bounded Mermaid editor and CLI proposal handoff. All returned strings (including labels, diff and source evidence) are **untrusted display text**: render through `textContent`/escaping, never as raw HTML, executable Mermaid, URL/src, SVG markup or embedded JSON script. Use the typed data structures below to construct safe local UI primitives. No source path should be interpreted as a filesystem URL.

## Exact scoped source

Both modules require a real registered project ID, current project `scope_token`, and full committed Git SHA. They check the canonical registered primary repository root/device/inode and project binding again on return. Only regular tracked blobs are read by literal repository path and exact Git object ID; no untracked/working-tree content for previews/maps, symlink or gitlink blobs, arbitrary file reads, credentials paths or fallback to current HEAD. `commit` is the selected revision, `head_commit` the separately observed actual HEAD or null, `stale` true when different or null when unknown. Historical previews are legitimate and never claimed current. Git metadata safety reuses the bounded P2 terminal guard: no forged/linked `.git` pointer, alternates, unsafe metadata links, unknown config or includes/filters/fsmonitor/promisor/worktree overrides. Ordinary owned primary Git repositories only; legitimate unusual configs or very large metadata trees are blocked rather than silently broadening scope. Trusted local filesystem and independently authorized project only, not a hostile same-UID TOCTOU sandbox.

Source path policy excludes known sensitive paths and credential-like values conservatively; not a full secret detector. All Git operations use a bounded, fixed, no-prompt/no-network environment and exact metadata/object commands. No filters, worktree execution, remote fetch, hooks or test execution. Limit tree metadata to 2 MiB and bounded process-group reads, text to 128 KiB, raster header inspection to 2 MiB, 15s operation budget. Unsupported/oversized inputs fail closed.

## Artifact read API

`artifact_workbench.list_artifacts(conn, project_id, scope_token, commit_sha, limit=200)` returns revision fields, `artifacts` (`path`, `kind`, `blob_oid`), `omitted_count`, and `unsafe_count`. Listing never reads blob bytes. `preview_artifact(conn, project_id, scope_token, commit_sha, path)` returns revision fields plus `path`, `kind`, `blob_oid`, exact SHA256/size (`sha256`, `bytes`), and a typed `preview`. Supported kinds:

- **Markdown** (`.md`, `.markdown`): `format: markdown-blocks`, `blocks: [...]` of heading with level, paragraph, list-item, fenced code with language/text, or a nested validated Mermaid graph. Plain inert text only. Inline link/image destinations are omitted; reference-style syntax is inert; raw angle-markup outside code and unsafe Mermaid fail closed. Code is text, never executed. This is a conservative document preview, not full CommonMark rendering.
- **Mermaid** (`.mmd`, `.mermaid`): `format: mermaid-graph`, `direction`, `nodes[{id,label,shape}]`, `edges[{source,target,label,style}]`. Only bounded `flowchart` / `graph` TD/TB/LR/RL/BT, simple rectangle/diamond/rounded nodes and fixed edge forms, optional plain short label. Unsupported syntax (click, styles, classes, subgraphs, directives, script-like or external content) denied. No original Mermaid passed to a renderer, no dynamic script library. Create UI with inert graph primitives.
- **Excalidraw** (`.excalidraw`, `.excalidraw.json`): `format: excalidraw-shapes`, `elements` of safe rectangles/ellipses/diamonds/text/lines/arrows/freedraw points with bounded finite coordinates, opacity, colors, stroke, angle and text. Duplicate IDs/JSON keys, unsupported/embedded/image/link/custom content, invalid or huge numeric values fail closed. Deleted elements omitted. No embedded assets, app-state scripts, links, arbitrary SVG or raw JSON passthrough. This is a safe primitive projection, not full Excalidraw editing/rendering fidelity.
- **Raster metadata** (`.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`): `format: image-metadata`, media_type, width, height, `validation: bounded-header-only`, `raw_image_returned: false`. Bounded signature/frame/header parsing with dimension/pixel limits, some format ending/length checks; not full image decode, malware scan or pixel rendering. No image bytes, EXIF, filename URLs or SVG. Original asset stays in authorized repository. An actual raster rendering feature requires separately vetted decoding and asset delivery; metadata is not an authenticity certificate.

## Explicit reviewed local edit (no public write endpoint)

`review_edit(conn, project_id, scope_token, commit_sha, path, proposed_text)` supports only existing regular tracked text artifact (Markdown/Mermaid/Excalidraw), not a new untracked file or raster. Both old and proposed sources validated with safe parser and byte bounds. Requires current exact HEAD and unchanged selected index entry, owner-controlled regular file whose bytes and execute-mode match the committed blob. Returns a plain-text bounded unified diff, exact old/new SHA256 and review digest bound to workspace DB canonical identity, project, commit, file path/blob and target inode/mode/content. It does not write. The owner reviews the **whole exact diff** as inert text, including explicit final newline changes.

`apply_edit(..., proposed_text, reviewed_digest=..., allow_owner=True)` is for the authenticated trusted local coordinator after the owner has approved that exact diff. This explicit boolean is not independently authentication. Never expose it to UI agents or untrusted requests. Recompute plan/digest and current HEAD/index/working source, scope, DB lock, verify nofollow directory/file identities/owner/no group/world write/hardlinks; then write/fsync a fresh private same-directory temp and atomic replace of only that target; fsync directory. Rejected/differing review, dirty/staged file, stale scope/commit, changed path or copied DB leave original unchanged. Result `written:true, committed:false`, new sha; no Git add/commit, push, arbitrary process or deployment. Retains actual file mode, not a claim of preserving arbitrary extended attributes. Owner must ensure exclusive checkout use; POSIX replacement is not atomic content CAS against adversarial concurrent same-UID writes, and fsync failure after replacement is reported as durability uncertain. No automatic apply or retry, no secret or content logs persisted. Full remote multi-user edit remains unimplemented pending isolation and auth integration.

## Visual Mermaid editor (local owner workflow)

Open **Artifacts → Inspect artifacts → Preview** on a supported current committed
`.mmd` or `.mermaid` file, then **Edit diagram**. The editor uses local
declarative graph primitives with selectable nodes, plain labels, three shapes,
five directions, add/remove nodes and connections, connection labels and four
edge styles. It does not execute or download Mermaid, parse arbitrary incoming
source, or render active HTML/SVG payloads. This authoring subset supports up to
24 nodes and 64 connections. Larger or less restricted committed diagrams remain
preview-only. Source text is deterministically normalized into node/edge
declarations; inspect the entire diff before accepting formatting changes.

**Review changes** calls the read-only scoped P3 API
`p3_artifact_graph_review` with exact commit/path and typed graph; the server
independently validates the old and proposed graph, exact roundtrip and current
clean index/file, returning bounded preview, full unified diff and an inert
proposal bound to the exact graph and revision. It performs no file mutation.
Changing the graph or project invalidates the displayed review.

**Download proposal** saves a JSON proposal (no scope token or owner credentials).
After reviewing the exact diff, the local owner may separately review it in the
CLI. Select the existing workspace DB and the recorded project ID explicitly:

```sh
agent-hq artifact-edit --db /absolute/workspace.sqlite --project-id 1 < mermaid-proposal.json
```

Only if the exact local review is approved, rerun the same command with
`--approve-digest <the-exact-reviewed-digest>`. The CLI resolves the current
project scope, validates the proposal and recomputes its review before applying
the existing protected single-file edit. Digest, project, content, current HEAD,
index and path must still match. The owner must ensure exclusive checkout use.
There is no browser apply route or remotely delegated approval. A write leaves
the working tree dirty and HEAD/index unchanged; the committed preview only
updates after a separate owner commit. No auto-commit, execution, deployment
or external upload.

## Project knowledge map

`project_knowledge_map.build_map(conn, project_id, scope_token, commit_sha, paths=None, limit=32)` returns same revision fields, `nodes[{id,label,kind,coverage,source?}]`, `edges[{source,target,relation,confidence,evidence}]`, `coverage`, and `confidence_labels`. `paths` can explicitly select unique supported tracked sources; otherwise deterministic capped selection favors manifests and docs, then Python/JS candidate sources. Total raw source budget 384 KiB, single source 48 KiB, max 200 nodes and 300 edges. Edges always reference emitted nodes. Source evidence is exact `{path,blob_oid,commit,line,method}`; line is numeric when parsed/lexical source line available, null for whole-document declaration. No raw source, versions, package scripts, runtime guesses or remote content returned.

- `recorded`: actual declaration at selected commit (Python AST static local import with uniquely resolved tracked path; JSON package dependency field declared, **not installed or running**; authored Mermaid node/edge, **not runtime connection**). No inferred service network or database data flow claimed from textual names.
- `inferred`: JavaScript/TypeScript anchored lexical relative-import candidate (not syntax/parser verified; could be text), directory convention grouping. Exact source evidence explains why each candidate is included. This is explicitly separate from recorded relation and runtime proof.
- `coverage`: eligible, selected, inspected, unselected, unsafe excluded, omitted edges, unresolved candidates, missing source paths/reason, source bytes and limits, exact observed source evidence, explicit gaps and `runtime_verified:false`. A missing or ambiguous target is a gap, not invented edge; uninspected tracked target node remains `source-not-inspected`. Unknown runtime dependencies/dynamic calls, other languages, deployment and actual traffic are **not verified**. No completeness claim for capped scans.

## Verification

`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_artifact_workbench.py -v` and `... -p test_project_knowledge_map.py -v`: actual disposable Git fixtures, real committed markdown/Mermaid/canvas/PNG, invalid/unsafe formats, path/hash/scope/rebind and stale historical previews, no external asset rendering, authorized text update and denied unsafe/staged/symlink/dirty/copy, exact relation source+blob/commit/line, confidence and budget/missing coverage. No user repo, network or remote action. Python 3.8 syntax verified; actual host interpreter tests separately recorded. Raw-image pixel rendering, a full Excalidraw canvas editor and remote writes are not provided.


For visual authoring, `test_artifact_graph_editor.py` exercises the actual CLI
and read-only HTTP dispatch with a disposable registered Git repository, scope
and invalid graph rejection, changed review/dirty working tree rejection,
and exact single-file write after explicit digest authorization.
`PLAYWRIGHT_MODULE=/path/to/playwright node tests/artifact_graph_browser.cjs`
uses the real packaged dashboard at `/#artifacts` in Chromium/WebKit on mobile and
desktop: edit node label/shape and dependency, review SVG primitives and exact
diff, download proposal, run the owner CLI against the temporary repo, and
reject stale edits. No live user repository or remote provider. Full Excalidraw
canvas authoring, raw raster rendering, and team/remote editing remain outside
this scope.
