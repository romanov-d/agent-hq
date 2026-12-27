# Project workstreams

Workstream joins four explicitly scoped local functions. It is not a second supervisor, a shell, or an OS-level permission sandbox.

## Reviewed context

Select a registered Git project and the exact full commit SHA. Enter individual literal relative paths as `instructions:AGENTS.md`, `spec:docs/spec.md`, or `allowed:src/example.py`. Only regular UTF-8 blobs at that commit are read; nothing is scanned automatically. Symlinks, submodules, binaries, untracked and secret-like files, known credential patterns, oversized files and packets beyond the declared byte budget are excluded. This is a conservative filter, not a guarantee of secret-free content. Review the complete selected text before approving; never approve credentials or private customer material.

A packet stores a manifest (relative path, role, Git blob ID, SHA-256, byte size), exact commit, budget and digest, not raw file text. Review materializes the pinned blobs on demand. Approve an exact digest and bind it to a queued mission task before its first attempt. On retry the runner reconstructs precisely the same packet from the pinned base; no unapproved new commit or file is substituted. Missing or changed content blocks the task before model invocation. The packet adds *reference data* to the existing prompt; it does not confer commands, tool access, network permission, authorization or an OS file access restriction. With no bound packet the runner behaves as before.

Example using a selected project ID or slug and registration token from its local project record:

```sh
agent-hq -p PROJECT workspace --project-token TOKEN context-prepare --commit FULL_SHA --budget 32768 --file instructions:AGENTS.md --file spec:docs/spec.md
agent-hq -p PROJECT workspace --project-token TOKEN context-review PACKET_ID
agent-hq -p PROJECT workspace --project-token TOKEN context-approve PACKET_ID --digest REVIEWED_DIGEST
agent-hq -p PROJECT workspace --project-token TOKEN context-bind PACKET_ID --task TASK_ID
```

All examples use placeholders. The dashboard exposes equivalent actions without shell commands. A manual MCP worker can request its own already bound packet using `workspace_context_read` and its current lease.

## Worker handoff

The sender must hold the live lease on its mission task. Address a real recipient task in the same project, choose a handoff, question or blocker, and record a short title and note. Optionally reference a recorded artifact anchored to the sender's checkpoint. `workspace_handoff_send`, `workspace_handoff_read`, and `workspace_handoff_ack` require live lease ownership; a worker cannot acknowledge another worker's inbox. Messages are untrusted reference data, never automatically injected into instructions or executed. Acknowledgment records receipt only, not task completion, proof or authorization.

The CLI counterparts `handoff-send`, `handoff-receive`, and `handoff-ack` accept a private lease through `--lease-stdin`, never argv. The dashboard reads scoped message records and pending counts only; no worker lease capabilities are sent to the browser. At most 200 messages are shown, pending first. The worker can acknowledge messages to reveal older pending records.

## Decisions, wiki and artifacts

Records and explicit relation edges belong to the immutable project registration. Create a decision or wiki entry, or select a specific regular committed artifact file. Links such as supports, documents, supersedes, depends on and references are operator-recorded only. Unrecorded relationships remain unknown. The graph shows bounded recent records and edges, not an inferred dependency scan. Search covers recorded text and optionally a single approved packet's explicit files; file hits show path, line and commit. Unselected files are never searched.

## Run desk and preview

Run desk shows a bounded view of actual mission events and recorded proof check exit/timeout metadata. It is not a raw terminal transcript, process list or shell and cannot execute commands. No command arguments, provider transcripts, environment, keys or absolute private paths are returned by this desk.

Start a trusted local project separately, for example through a reviewed workspace recipe where supported. Explicitly approve an exact `http://127.0.0.1:PORT/path` link with an unprivileged port. The dashboard does not fetch, proxy or embed that endpoint, and cannot infer whether it is running. Clicking **Open preview** navigates a separate browser tab; nothing is fetched merely by registering or listing it. A finite recipe that already stopped is not an available preview. Remove or replace the reviewed link when done.

## Verification

Run the standard Python tests and the scoped fixture:

```sh
python3 -m unittest discover -s tests -p test_workspace_p1.py -v
HQ_WORKSTREAM_MATRIX=full node tests/workstream_browser/run.cjs
```

The optional browser test requires preinstalled Playwright with Chromium and WebKit. It creates marked temporary synthetic Git repositories and SQLite, plus a separate loopback preview serving only a test heading. No user database or model key is used. It checks all four tabs in both themes and widths, reviewed packet approval/binding, worker handoff, explicit relations, search scope, preview only after click, project switch isolation, console errors and page overflow. Screenshot path is printed. The Python tests include a deterministic fake provider process, not authentication or a model-backed session.
