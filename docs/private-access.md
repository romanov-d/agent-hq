# Private owner metadata API (experimental foundation)

**Local-only, opt-in and separate from the existing dashboard.** This is the first
part of roadmap #54, not a remote/team deployment. The existing `agent-hq ui`
remains on its trusted loopback HTTP interface; never forward its raw port to a
public network. The new API binds only to IPv4 `127.0.0.1`, requires TLS and a
provisioned single-owner credential, with an optional static metadata UI but no raw terminal,
runner, account/model integration, proxy mode or public listener. Do not put
this API behind a public proxy either. It does not yet support RBAC, OIDC/SSO,
multiple owners, remote workers, browser pairing, tool approvals or project
mutations. Those are independent roadmap gates.

## Explicit setup

Use a trusted local machine with Python 3.8+, an existing **private** initialized
Agent HQ workspace database and a certificate/key that the intended client can
verify. No program here downloads certificates, installs services, calls a model,
creates an account or opens a public port. All paths must be absolute; store
files and the TLS private key in owner-only directories (mode `0700`), with
owner-only regular files (mode `0600`). No symlink or hardlinked storage file,
loose permissions, missing DB or unsupported project-scope schema is accepted.
The workspace is opened with SQLite's read-only URI and `query_only`, not
`core.connect()`; no implicit initialization/migration. SQLite may use its
normal WAL/SHM companions inside that private directory. Do not use shared or
network filesystems for these databases.

Try a **disposable** example with no private records first:

```sh
umask 077
ROOT="$(mktemp -d)"
bin/agent-hq sandbox init --db "$ROOT/workspace.db" --example
python3 -m agenthq.private_access provision \
  --auth-db "$ROOT/owner.db" --workspace-db "$ROOT/workspace.db" \
  --project-id 1 --credential-out "$ROOT/credential.json"
```

For an existing workspace, select one or more exact registered project IDs with
repeated `--project-id ID` (at most 128), inspect the chosen scope, and use new
private output paths. Neither provision nor issue can overwrite a credential
file or database. The separate `owner.db` holds one owner's explicit policy,
workspace file identity, project registration nonces and **hashed** credentials.
Project registration nonces are identity fences, not passwords. Rebinding or
re-registering an ID does not grant access to the replacement. A copied/restored
workspace file is not the previous identity even if it has the same project
IDs. Do not back up or restore `owner.db` along with ordinary workspace data;
provision a new owner policy after restoring workspace data into a new file.

The credential JSON file has a high-entropy one-time secret, not a default
password or token to check into source. Keep it private; do not paste it into
chat, URL, shell arguments, request logs or screenshots. It expires after five
minutes by default (bounded `--credential-ttl` up to 600 seconds). On concurrent
login attempts only one consumes it. Server prints no secret.

For local-only verification, one can create an explicit disposable TLS test
certificate; the following requires an already installed OpenSSL. For any
other certificate, obtain it from your trusted local/organizational PKI and
ensure the client verifies the IP SAN. Do not disable certificate validation.

```sh
cat > "$ROOT/tls.cnf" <<'CONF'
[req]
prompt=no
distinguished_name=dn
x509_extensions=v3
[dn]
CN=Agent HQ loopback test
[v3]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage=serverAuth
CONF
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -config "$ROOT/tls.cnf" -keyout "$ROOT/key.pem" -out "$ROOT/cert.pem"
chmod 600 "$ROOT/key.pem"
python3 -m agenthq.private_server --auth-db "$ROOT/owner.db" \
  --cert "$ROOT/cert.pem" --key "$ROOT/key.pem" --port 7789
```

The API uses TLS 1.2 or newer. It requires the exact canonical Host
`127.0.0.1:PORT`, rejects forwarded identity/address headers, wrong Origins,
cross-site requests and duplicates of security-sensitive headers. Neither
`X-AgentHQ: 1` from the legacy dashboard nor a project ID/nonce authenticates a
request. Client must verify the server's certificate and hostname/IP. The
following local HTTPS client uses the test certificate directly as its trust
anchor (no system trust changes). From a second terminal, set `ROOT` to the
same private directory and run:

```sh
python3 - "$ROOT" <<'PY'
import http.client, json, ssl, sys
from pathlib import Path
root = Path(sys.argv[1])
ctx = ssl.create_default_context(cafile=str(root/'cert.pem'))
origin = 'https://127.0.0.1:7789'
credential = json.loads((root/'credential.json').read_text())
def request(method, path, body=None, headers=None):
    conn = http.client.HTTPSConnection('127.0.0.1', 7789, context=ctx, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        value = json.loads(response.read())
        if response.status != 200: raise SystemExit('Request rejected: %d' % response.status)
        return value, response.getheader('Set-Cookie')
    finally: conn.close()
reply, cookie = request('POST', '/api/private/login', json.dumps(credential),
                        {'Origin':origin,'Content-Type':'application/json'})
headers = {'Cookie':cookie.split(';',1)[0]}
try:
    data,_ = request('GET','/api/private/projects',headers=headers)
    print(json.dumps(data,indent=2))
finally:
    request('POST','/api/private/logout',headers={**headers,'Origin':origin,'X-HQ-CSRF':reply['csrf']})
PY
```

Delete the consumed one-time credential file through ordinary private file
management when you no longer need it. Never send or store the session/CSRF
response in logs or source. API read results contain only explicitly granted
project IDs, allowlisted status and counts of board tasks, missions, mission
task states and attempt states. Counts of `verified` reflect recorded state,
not execution proof or current independent evidence. Missing/stale grants do not
become green records. Names, titles, free-form entries, repository paths,
clients/payments, provider accounts, checkpoint data, tokens, scope nonces,
logs and command output are not returned. No SQL, arbitrary path or project
selector is accepted from a request outside the explicit grant set.

## Endpoint and auth boundary

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/private/login` | Exact Origin, JSON `{ "credential": "…" }`, consumes one valid token; establishes opaque `__Host-HQSession` (Secure, HttpOnly, SameSite=Strict, Path=/), returns CSRF token and expiration seconds. |
| GET | `/api/private/projects` | Session required; counts-only metadata bounded to still-matching grants. |
| GET | `/api/private/projects/ID` | Session required, and exact currently registered, granted project ID; missing/stale/foreign ID all same 404. |
| GET | `/api/private/projects/ID/jobs` | Dashboard opt-in only, authenticated exact current registration; latest 25 job IDs, states and cancel-request booleans; no spec or trace. |
| POST | `/api/private/logout` | Exact Origin + session + `X-HQ-CSRF` header; invalidates session, clears cookie. |

Only one active session is issued; default 1800 seconds, `--session-ttl` up to
3600 seconds. A copied bearer cookie remains sensitive until expiry or
revocation; this is not device-bound authentication. The one-time credential,
expired sessions and logout replay are denied. Tokens use 256 random bits and
stored hashes separate credential, session and CSRF domains. The browser
cookie and CSRF response are intentionally separate. GET has no state-changing
workspace operations. Credentials/sessions are not accepted in URLs. Exact
Origin on POST, same-origin GET checks where present, Strict cookie, no CORS
and no forwarding overrides. Responses are JSON, non-cacheable, frame denied,
CSP default-none; request body, connection lifetime, active handlers and
per-process login/request rates bounded. Rate window counters are in memory and
restart with the process; this is not distributed DoS protection. No request
logs (including malformed input); error responses are fixed and redacted.

A trusted server-side caller uses `Access.authorized(session, project_id=ID)`
for scope validation and a paired read transaction. It acquires a serialized
auth transaction, checks session and current project registration nonces inside
the pinned read-only workspace snapshot, and yields an immutable owner
principal (`owner_id`, `project_ids`, `project.metadata.read`) plus the
read-only connection for internal queries. This is not a general client-side
SQL API, role hierarchy, authorization for a different action, nor a worker
credential. The only HTTP read DTO is the counts summary above. Revocation is
linearized relative to scoped read authorization. An already authorized response
in flight is not retroactively erased from a client. Local filesystem/OS account
ownership is a trust assumption, not adversarial host isolation.

## Revocation, expiry and rotation

The owner can explicitly revoke outstanding credentials and sessions without
restarting the API, even when the workspace file is unavailable/replaced:

```sh
python3 -m agenthq.private_access revoke --auth-db "$ROOT/owner.db"
```

To issue another one-time login, use a fresh credential output. Rotation
invalidates **all** previous sessions and pending credentials, not just the
last issued file. This does not change the owner/project grant policy.

```sh
python3 -m agenthq.private_access issue --auth-db "$ROOT/owner.db" \
  --credential-out "$ROOT/new-credential.json"
```

Stop the service with Ctrl+C; no autostart is installed. Stored hashed sessions
persist across normal service restart until expiry/revocation. Revoke before
retiring the policy or changing the trust boundary. Expiry is based on the
trusted host wall clock; a clock earlier than issuance is rejected. This isn't
an IdP, credential manager, or production-ready remote auth gateway.

## Verification

`python3 -m unittest discover -s tests -p test_private_access.py -v` creates a
private synthetic database and ephemeral certificate (requires OpenSSL), starts
a genuine TLS listener on loopback with an OS-assigned port, verifies the
certificate, and exercises scoped reads, one-time concurrent replay, CSRF,
logout, expiry/revocation and rotation, wrong certificate/name/origin/Host,
forged scope/forwarded headers/cookie, stale project/reused IDs, copied DB file
identity, input and rate limits, file permissions and explicit CLI lifecycle.
Tests make no external requests, no live provider calls, and do not read a
personal workspace. This foundation does not claim public-network suitability
or team-grade auth; future remote ingress, OIDC/RBAC, mobile pairing, worker
credentials and runtime controls require their own acceptance tests.

## Optional private owner UI

`python3 -m agenthq.private_server --auth-db AUTH --cert CERT --key KEY --port 7789 --dashboard` adds only the static read-only screen at `https://127.0.0.1:7789/api/private/ui`. Without `--dashboard`, these static routes are not served. Open with a correctly trusted certificate (do not disable TLS validation for a real deployment). The one-time credential is entered into the local password field; session is Secure/HttpOnly/SameSite Strict and expires/revokes exactly as the API. No browser storage of credential or CSRF token; reload retains only authenticated session cookie, logout can rotate a CSRF nonce via same-origin protected POST. Only granted project IDs/status counts are displayed, no legacy dashboard, private source, task text or model actions. UI is intentionally not a remote/team deployment. The metadata-only default is unchanged. For explicit owner-authorized local draft messages, see [optional project chat](local-project-chat.md#optional-owner-private-dashboard); that separate opt-in never dispatches a model or exposes the legacy dashboard.

Browser test uses only an ephemeral synthetic cert pinned by its exact test SPKI; production trust is not changed. `AGENTHQ_TEST_PRIVATE_UI=1 PLAYWRIGHT_MODULE=/path/to/playwright python3 -m unittest discover -s tests -p test_private_access.py` includes verified TLS and the actual sign-in/reload/mobile/sign-out browser path.

The optional owner dashboard now clears private details when hidden or offline, rejects in-flight stale UI responses after sign-out, and exposes only a bounded recent job ledger for an exact authorized current project registration. It uses the existing TLS cookie/session/CSRF boundary, without any additional mutation endpoint. A recorded job or cancel request is not proof of worker liveness or process termination. The browser rechecks visible status periodically; remote authorization, team browser sessions, public ingress and physical-device deployment are not included.
