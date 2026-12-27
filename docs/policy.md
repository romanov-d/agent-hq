# Explain an action before reviewing it

`agent-hq policy explain` (alias `dry-run`) compares **one structured proposal**
with a local rules file chosen by the operator. It never opens the Agent HQ
database, launches a tool, changes the project, or authorizes another command.
It reports which rules matched, their combined decision and the reason. It is
not an OS sandbox, signature, user identity check, or runner enforcement.

Try it offline from this checkout:

```sh
ROOT=$(mktemp -d)
ROOT=$(cd "$ROOT" && pwd -P)
mkdir "$ROOT/src"
printf 'sample\n' > "$ROOT/src/note"
python3 - "$ROOT" <<'PY'
import json, sys, time
from pathlib import Path
r = Path(sys.argv[1])
common = {"schema": 1, "project": str(r)}
rule = {"id": "read-src", "effect": "allow", "tool": "files", "action": "read",
        "cwd_prefix": ".", "path_prefix": "src", "argv": []}
plan = dict(common, tool="files", action="read", cwd=".", path="src/note",
            argv=[], expires_at=int(time.time()) + 600)
(r / "rules.json").write_text(json.dumps(dict(common, rules=[rule])))
(r / "plan.json").write_text(json.dumps(plan))
PY
bin/agent-hq policy explain --root "$ROOT" --rules "$ROOT/rules.json" --plan "$ROOT/plan.json"
```

The example reports policy `allow` but decision `ask` (`exact_review_required`).
Inspect both files yourself. To see the decision for that exact review, rerun
the command with `--reviewed-digest <digest-you-inspected>`. It returns
`allow` with `executed: false`; it does not perform the read. Do not pipe the
digest straight back as an approval. A digest is public and is not a credential.
Exit codes are 0 allow, 1 ask, 2 deny, including malformed inputs.

- Both JSON files must declare schema 1 and the canonical absolute path of the
  chosen project. Unknown fields, duplicate JSON keys, links in place of input
  files, non-regular files and inputs over 64 KiB are rejected. Use trusted
  rules maintained outside agent control if making a human review decision.
- Rules have an ID, effect and the exact fields shown above. Match means
  tool, action and full argv are equal and both component-wise path prefixes
  match; `src` does not match `src-old`. At most 128 rules. Every rule must be
  valid. Precedence is deny > ask > allow, independent of rule order. No
  match asks. An ask or deny rule cannot be overridden by supplying a digest.
- `files/read` and `files/write` plan a single regular file with empty argv.
  `path` and `cwd` are both relative to the project root (not to each other).
  Existing parents are mandatory; only write may name a new final component.
  Reject links, hard-linked files, traversal, special files, ambiguous casing,
  reserved `.git`/`.agent-hq`/`.agenthq` paths and unsupported characters rather than
  guessing their meaning. No payload or file contents are accepted or read.
- `git/status` accepts exactly `["git","status","--short"]` or the same array
  plus `"--branch"`. `git/diff-stat` accepts exactly
  `["git","diff","--no-ext-diff","--no-textconv","--stat"]`. For Git set
  plan `path` and rule `path_prefix` to JSON null. These observations cover
  plain local checkouts only, not nested checkouts, linked worktrees, bare repos
  or submodule gitdir pointers. Git is never invoked. No shell command strings,
  interpreters, wildcards, or generic command execution.
- A plan needs `expires_at` (Unix seconds, future and no more than 24h away).
  The digest binds the complete plan, rules and observed filesystem identities.
  An expired, changed, differently scoped or invalid plan denies. Target
  observations are metadata, **not content hashes**. This command does not
  resolve races or certify that a later execution would be safe. Existing
  runners retain their own, separate explicit authorization requirements.

For a local, readable preflight view, append `--format html > preflight.html`
to the same command and open the resulting file. It shows the scope, exact
argv, proposal, result, reason, matched rules and digest. An invalid scope is
withheld. Static HTML uses no JavaScript, network, or action buttons; the exit
code still represents allow/ask/deny. **Keep the file private**: a validated
proposal includes its real project and target paths. This report is separate
from the live dashboard.
