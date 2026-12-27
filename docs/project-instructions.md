# Managed project instructions

This optional local operator command appends one bounded Agent HQ coordination
block to the exact registered Git worktree root's `AGENTS.md` or `CLAUDE.md`.
It never installs automatically. It does not activate hooks, configure a
provider, modify a global rules file, initialize a database, commit or push Git
changes, authenticate a model, or execute a model. The two supported files are
independent. Having an instruction file is not proof that a particular agent
has loaded it, nor a permission boundary.

## Quick start (owner)

From the repository root, not an arbitrary parent or nested folder, first
review the existing instruction file and run the read-only local preview:

```sh
agent-hq project-instructions inspect --file AGENTS.md --operation install
```

The preview reports the exact fixed coordination excerpt, the before/after
existence, byte lengths and SHA-256, POSIX modes, registration digest, and a
`review_digest`. Existing instruction text is never printed. The database is
the existing canonical local workspace (override via `--db` on each command if
needed). No database, registration or backup is created by inspection.

If the current file and proposed change are acceptable, explicitly apply the
exact digest from that preview (replace the placeholder):

```sh
agent-hq project-instructions install --file AGENTS.md \
  --reviewed-digest REVIEW_DIGEST --allow-owner
```

Review anew for the other file, `CLAUDE.md`, if you use that client. The
owner flag expresses an explicit local operator decision, not an identity
credential. An agent must not invent this approval or use this CLI to grant
itself permissions. Existing global provider configuration and nested
instruction files are outside this command's scope.

Inspect and apply are separate commands. Duplicate installs are no-ops,
surrounding bytes and line endings are preserved, and modified, duplicated or
legacy/manual marker blocks fail closed; resolve them manually. Existing files
must be owner-owned, one-link, regular UTF-8 text up to 128 KiB. File POSIX mode
is retained, new files use 0644. The command replaces existing files atomically,
so specialized ACLs/extended attributes and inode identity are not promised to
survive; for those files use manual editing instead.

## Uninstall and recover

Preview and approve removal of only the exact managed block:

```sh
agent-hq project-instructions inspect --file AGENTS.md --operation uninstall
agent-hq project-instructions uninstall --file AGENTS.md \
  --reviewed-digest REVIEW_DIGEST --allow-owner
```

Uninstall leaves unrelated policy, including text added after installation,
unchanged. If that leaves an empty file, it retains the empty file. To recover
the exact previous state (including an originally absent file), use the
`backup_id` emitted by a mutation:

```sh
agent-hq project-instructions inspect --file AGENTS.md \
  --operation restore --backup BACKUP_ID
agent-hq project-instructions restore --file AGENTS.md \
  --backup BACKUP_ID --reviewed-digest REVIEW_DIGEST --allow-owner
```

Recovery is valid only for the same database identity, project registration,
Git root identity, instruction filename and actual post-operation image.
Restoring across another registration or over later user edits is refused.
Restore writes its own recovery copy before changing the target.

The owner-private backup directory is adjacent to the existing workspace
SQLite database (not in a Git repository), mode 0700, with content-addressed
0600 JSON recovery files. It contains original instruction bytes: protect it as
private workspace data and don't distribute or commit it. The command keeps a
maximum of 64 receipts per workspace (each at most 256 KiB), reuses identical
receipts and stops at capacity without deleting anything. Review and remove
unneeded recovery receipts manually if capacity is reached. The database itself
stays unchanged.

## Safety and verification

The command fences exact durable DB registration and directory/Git marker
identity, checks the actual Git top-level through the existing restricted
metadata probe, rejects symlinks/hardlinks/nonregular files, and rechecks file
content, size, mode, inode and timestamps before a mutation. It serializes
cooperating project writers using a root directory lock and fences registration
updates using a SQLite transaction. If a separate editor changes the file
between preview and apply, the pending digest is stale. POSIX rename is atomic
but cannot compare-and-swap a hostile same-UID external writer between the
final check and the write; use exclusive local editing while applying. There is
no claim of isolation from an attacker already running as the same user.

Actual local executable tests exercise stale content/inode/registration, fake
and replaced roots, missing workspace, malicious links, corrupted or insecure
backups, incompatible backup scopes, capacity, independent files, exact
restoration and concurrent application. No real user project or provider
account is used.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_managed_instructions.py -v
```
