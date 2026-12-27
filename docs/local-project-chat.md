# AF-03: local project chat ledger and optional private dashboard

This is a private, provider-neutral conversation lifecycle for **one exact current registered project**. An optional owner-authenticated TLS dashboard can record and cancel local drafts. No actual LLM chat, provider account login, remote API, native tool execution, subscriptions, or streaming is enabled. A deterministic local fixture is available for exercising real persistence, authorization, review, run, cancellation and results. It never executes the message or project files.

## Local owner operation

From the registered project folder, with the reviewed Agent HQ checkout available to Python, choose an **existing owner-controlled workspace DB** and a separate **new chat DB in an existing private owner directory outside source repositories**. Do not store chat files in Git or share them. For example, from the current project directory, set the paths in the local terminal (replace these with your actual paths):

```sh
export PYTHONPATH=/absolute/reviewed/agent-hq-checkout
WORKSPACE=/absolute/private/workspace.sqlite
CHAT=/absolute/private/project-chat.sqlite
python3 -m agenthq.local_chat --workspace-db "$WORKSPACE" --chat-db "$CHAT" init --allow-create-store
python3 -m agenthq.local_chat --workspace-db "$WORKSPACE" --chat-db "$CHAT" new --provider fixture --allow-record
```

Note the returned conversation ID and revision. Send a synthetic message through stdin (never put private prompt text into argv or shared shell history):

```sh
python3 -m agenthq.local_chat --workspace-db "$WORKSPACE" --chat-db "$CHAT" send CONVERSATION_ID --revision 1 --allow-record
```

Type the message and finish stdin (Ctrl-D on Unix). The command returns a draft turn ID, digest and new revision but does **not** call an adapter. Review that exact draft:

```sh
python3 -m agenthq.local_chat --workspace-db "$WORKSPACE" --chat-db "$CHAT" review CONVERSATION_ID TURN_ID --revision 2
```

Only after explicitly approving the reviewed digest, run it:

```sh
python3 -m agenthq.local_chat --workspace-db "$WORKSPACE" --chat-db "$CHAT" run CONVERSATION_ID TURN_ID --revision 2 --review-digest EXACT_REVIEW_DIGEST --allow-run
```

The deterministic fixture hashes the exact input bytes and returns `kind: local_fixture_checksum`, byte count and SHA-256. It is explicitly **not an assistant/model answer**. Selecting a known real provider (`codex`, `claude-code`, `opencode`, `copilot`, or `acp`) allows a stored draft only; an explicitly reviewed attempt to run records `unavailable / adapter_not_enabled`, with no provider launch or account request. Provider authentication remains unverified.

Read only conversation metadata with `list` or `show CONVERSATION_ID`. An explicit `show CONVERSATION_ID --include-messages` reads the local raw message bodies; only do so after the user has allowed that audience. Cancel a draft or running turn with `cancel CONVERSATION_ID TURN_ID --revision CURRENT_REVISION --allow-cancel`. A canceled run cannot accept a later fixture result. If the local process is interrupted before finishing, a retained running item requires explicit cancellation/review; no background resume, retry, duplicate dispatch or process-stop claim.

## Storage and trust boundary

The new DB is created with an exclusive no-follow open and private 0600 mode, with no overwrite; parent is an owner-controlled canonical directory. It is linked to the exact registration digest of the current project/workspace (including workspace inode), and its own canonical file identity. Project rebind, different repo, copied store, copied workspace, unsafe file mode/symlink or unknown schema fails closed. If initialization is interrupted and leaves an empty file, it is refused rather than overwritten. The original workspace is read-only throughout. There is no global conversation discovery, auto initialization or migration. Bound local chat data cannot simply be moved/copied to authorize recovery; a separate reviewed export/recovery protocol remains to be implemented.

Message bodies are owner-private **local plaintext**, not encrypted storage or a vault. Keys, passwords and secrets must not be put into chat. There are no provider-key fields, credential loading, login, external prompts or native session imports; an initial credential-pattern exclusion is only a narrow safeguard, not a guarantee of secret detection. Do not transmit bodies to a model just because the current project is registered. The local OS account, file ownership and trusted caller are the boundary, not protection against malicious code with access to that same account. This store is separate from the HQ workspace backup and requires an eventual explicit private backup/export/retention workflow; there is no cloud sync.

Each conversation has an immutable selected provider label, monotonic revision, at most 64 bounded turns (8 KiB each), with at most 32 conversations per store. Draft recording, reviewed run, and cancel require explicit local approval flags. Review pins the selected store/registration, conversation, turn, revision, provider and message digest. A transaction consumes that draft into a one-shot running fence; a late result must still match the fence/revision and local scope or be discarded. Fixed errors are stored without runtime exceptions. The fixture cannot become an execution proof, and there is no external side effect to reconcile.

## Optional owner-private dashboard

The existing [private access](private-access.md) TLS loopback dashboard can show this conversation store, but only when the owner prepares the exact project DB as above and explicitly starts the private server with its project ID and private file:

```sh
python3 -m agenthq.private_server --auth-db AUTH --cert CERT --key KEY --dashboard \
  --chat-store PROJECT_ID=/absolute/private/project-chat.sqlite
```

Replace the placeholders with your authorized policy, trusted certificate/key, actual numeric project ID and previously initialized chat file. Keep the parent directory mode 0700 and the DB mode 0600. A separate `--chat-store` may be specified for each selected project. No store is created automatically, no private paths are sent to the browser, and a replaced store is refused until the owner explicitly restarts with a reviewed file. Use the existing trusted TLS setup and one-time owner credential. The ordinary local dashboard, disabled private dashboard and an unauthorized project have no chat endpoint/data.

Open `/api/private/ui`, sign in, and select **Private chat** on the explicitly bound, currently granted project. Create a conversation with a provider label, open an existing conversation to read the stored messages, save a local draft, or cancel a pending draft. The UI requests no model account or API key. Real-provider labels identify intent only; no request is dispatched. Existing local test receipts may be shown as checksum records, never model answers, and the fixture cannot be launched through the UI.

A session-bound CSRF token is required even for private message reads. The server verifies the exact current project ID and registration token, authorization, store inode and revision on each request. No browser storage of bodies/credentials, no transport through the legacy state API, and sign-out/offline/backgrounding clear the displayed private details. Concurrent or stale actions are refused rather than silently overwritten. A session CSRF refresh in another tab can invalidate this view; reopen under the current owner session. Browser users must still treat messages as private plaintext and avoid entering passwords or keys. No team sharing, remote network service or chat backup/export is enabled.

## Integration contract / remaining work

`agenthq.local_chat.Store` exposes `new`, `list`, `show`, `send`, `review`, `run`, `cancel`. This is a local trusted API; explicit Boolean flags are operation opt-ins, **not authentication**. The optional owner-private dashboard obtains independent session authorization, pins the selected project/workspace and configured store, enforces exact same-origin and CSRF boundaries, and exposes only local draft operations. It deliberately omits run/review dispatch from the browser. Never transport arbitrary DB paths, shell commands, login credentials or arbitrary callbacks from the browser into this API.

Actual chat requires separately implemented and reviewed adapter-specific official authentication or authorized API credentials, secure key storage/references, provider runtime and tool consent, real streaming normalized events, rate/budget accounting, owned-process cancellation, reviewed data egress and tests. Only then add live provider/model selection and label supported operations for each verified adapter. Existing external coding agents can keep using the provider-neutral Agent HQ CLI regardless of this optional chat feature.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_local_chat.py -v
```

The tests exercise actual local CLI stdin, persistent SQLite records in synthetic projects, wrong scope/copy/file permissions, wrong revision/digest/consent, recognized credential rejection, unavailable real providers, completed fixture, canceled fixture with concurrent late-result discard, and fixed failure handling. No actual provider or external request is invoked.
