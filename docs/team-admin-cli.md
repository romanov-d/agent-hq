# Local team administration (P2 #58)

Manage the existing authenticated team core from a terminal. No new HTTP route, owner impersonation, hosted identity, shared user credential or default administrator.

Start with an explicitly provisioned private workspace and active organization-admin credential (see [initial trusted setup](team-access.md)). Workspace SQLite and its journal companions must be inside an owner-only directory (0700), with owner-only files (0600). The CLI opens an existing DB only; it does not migrate, bootstrap a new organization, or admit a new project registration. Existing team authorization remains authoritative. An org-admin role can manage memberships and grants; it does **not** imply project data access.

```sh
python3 -m agenthq.team_admin --help
```

The examples use shell variables `DB`, `ORG`, `MEMBER`, `PROJECT`, and `REVISION` containing only paths, non-secret identifiers or the revision returned by inspect. The organization-admin credential and (for project commands) its registration token are requested via non-echoing terminal prompts. Do not paste credentials in command arguments, shell environment, docs or logs.

## Members and role changes

```sh
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" members
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" inspect "$MEMBER"
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" set-org-role "$MEMBER" reviewer --revision "$REVISION" --apply
```

Copy the exact current revision from inspect. Any role change, even a change away and back, invalidates an old revision; re-inspect before retrying. Lists are bounded and return `next_after` for the next page. The actor ID is resolved from the credential, never an argument. Member state (invited/active/revoked) is independent of role.

A project grant is separate from an organization's role. Inspect in the project scope before making a project change:

```sh
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" --project "$PROJECT" members
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" --project "$PROJECT" inspect "$MEMBER"
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" --project "$PROJECT" set-project-role "$MEMBER" operator --revision "$REVISION" --apply
```

`remove-project-role` uses the same arguments minus the role. `revoke-member` is organization-wide and requires a fresh organization-scope revision, without `--project`. Revoking a member invalidates their access and pending invitations. Removing or demoting the last active organization admin is denied. All four roles use the existing permission matrix. Assigned roles shown in this roster do not prove someone holds a current unexpired credential.

## Invitation and activation

Use an explicit **new** destination in an owner-only directory. Existing files are never overwritten. Use a safe private handoff, not a public message or shared clipboard.

```sh
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" --project "$PROJECT" invite --role viewer --project-role reviewer --out "$PRIVATE_INVITATION_FILE" --apply
python3 -m agenthq.team_admin --db "$DB" --org "$ORG" activate --out "$PRIVATE_ACCESS_FILE" --apply
```

The first command requires current org-admin authority and a live project registration; the optional project and project-role must be supplied together. It writes the existing one-use invitation as `{"credential":"..."}` to an exclusive 0600 file, never standard output. The second command prompts for that invitation, not the admin's access credential. It writes the recipient's own newly issued access credential in the same file format. The recipient may then use [team work CLI](team-work-cli.md). Invitations expire in one hour by default; token reuse, a different tenant and revoked/stale registrations are denied. This is a **local trusted workspace** workflow; sharing actual DB files or running the CLI over an untrusted remote service is not a supported multi-user deployment. Keep usable trusted local admin authority for recovery. Fresh restore quarantines existing team invitations and credentials.

## Verification and scope

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_team_admin.py -v
```

Tests use two synthetic organizations, native SQLite, real role history, exclusive files and a normal POSIX terminal. No external service, actual workspace, broad bearer administration or remote login is used. Remote multi-user authentication and browser team administration are still separate work.
