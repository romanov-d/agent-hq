# Local authenticated team workspace

The separate `team_workspace` read model uses actual organization membership and
per-project grants already provided by [team access](team-access.md). It is not
the owner Portfolio screen or a browser session. The current authorization
schema represents one organization tenant, not nested sub-teams. No credentials
are sent to a provider, written to browser storage or added to server routes.

## Use from a trusted local terminal

An owner first admits exact project registrations and grants access to the
member according to the existing team-access documentation. Share the resulting
access credential privately. From a trusted local checkout:

```sh
python3 -m agenthq.team_workspace --database /path/to/existing.db --org example-org projects
```

The terminal prompts without echo for the credential. Copy a project's
`project_id` and `registration_digest` from the authorized list:

```sh
python3 -m agenthq.team_workspace --database /path/to/existing.db --org example-org report \
  --project ID:REGISTRATION_DIGEST --days 7
```

Repeat `--project` for up to 20 references, or use `--empty` explicitly. Periods
are 7, 30 or 90 days. The output is JSON for local tooling; there is no automatic
export or transmission. The database is opened **read-only**; no migrations,
initialization or writes. Credentials cannot be supplied in argv/environment
and a noninteractive invocation is refused. Invalid CLI options receive a
generic error (argument values are never repeated; abbreviation is disabled).
The CLI assumes a trusted local process and OS account; anyone able to read the underlying database outside
this application can bypass application authorization.

## API contract and scope

```python
from agenthq import team_workspace

available = team_workspace.authorized_projects(conn, credential, org_id)
report = team_workspace.report(conn, credential, org_id, project_refs=[
    {"project_id": project_id, "registration_digest": exact_digest}
], start_utc=start_utc, end_utc=end_utc)
```

A digest is a selector, never an authorization token. The credential's active
organization membership and exact, current `project.read` and `project.counts`
grants are verified for every requested registration, in the same SQLite read
snapshot as the report. A separate explicit grant is required even for an
organization admin. No automatic all-project scope; empty selection still
requires an authenticated member. Conflicting, replaced, ungranted and foreign
project selectors fail as a whole without partial report. A revocation committed
during an already-authorized read takes effect on its next request: it cannot
splice new authorization or data into the in-flight SQLite snapshot.

The inventory returns only the authenticated member's granted live projects;
stale registrations are omitted. It rejects inventory above 256 candidate
grants, rather than silently truncate. The report uses the existing portfolio's
record budget and unique-registration aggregation, with each selected project
counted once. Legacy data without creation-time registration proof does not
contribute. No repository paths, raw scope token, credential, member id, raw
prompts, billing/account metadata, or legacy cost/price estimates are exported.
The team projection does not even read the billing-account/line or legacy
receipt tables; its usage coverage describes only the remaining native and
normalized sources. An owner report retains its existing complete local
projection. Token observation lanes stay separate; missing observations stay unknown;
summed agent-seconds are reported-subset durations, not team elapsed time or
a count of unique humans/agents.

## Verification and limits

```sh
python3 -m unittest discover -s tests -p test_team_workspace.py -v
```

Tests use disposable SQLite databases, two organizations, four roles, grants,
revocation, expiry, credential rotation, re-registration, and a real PTY CLI
with a synthetic credential. The owner dashboard and its unauthenticated local
API do not expose this team workspace. Shared browser authentication, external
OIDC/SSO, organizational sub-teams, and network deployment are not implemented;
do not expose the owner dashboard to team members or on a public network.
