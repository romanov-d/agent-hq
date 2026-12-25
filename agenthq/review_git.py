"""Read-only, bounded object inspection. Never read untracked files or run repo commands."""
import fnmatch
import re
from . import proof

SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(repo, *args):
    return proof._git(repo, proof._env("/nonexistent-agenthq"), *args)


def commit(repo, sha):
    require(isinstance(sha, str) and SHA.fullmatch(sha), "full Git commit required")
    require(git(repo, "cat-file", "-t", sha).strip() == b"commit", "object is not a commit")
    return sha


def trees(repo, sha):
    commit(repo, sha)
    result = {}
    for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", sha).split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, typ, oid = meta.decode("ascii").split()
        name = name.decode("utf-8")
        require(all(c.isprintable() for c in name), "unsupported control characters in path")
        result[name] = (mode, typ, oid)
    return result


CATEGORIES = {
    "build": (("Makefile", "Cargo.toml", "package.json", "pyproject.toml", "go.mod"), "Specify a reproducible build and record its result."),
    "tests": (("tests/*", "test/*", "*.test.js", "*_test.go"), "Declare a test command and record proof on this commit."),
    "documentation": (("README*", "docs/*"), "Add setup and usage documentation."),
    "environment": ((".env.example", ".env.template", ".tool-versions", "rust-toolchain.toml", ".python-version", ".nvmrc"), "Document environment variables and runtime versions without credentials."),
    "security": (("SECURITY.md", ".github/SECURITY.md"), "Add a disclosure policy and attach an exact-commit scan."),
    "ci": ((".github/workflows/*", ".gitlab-ci.yml", ".buildkite/*"), "Add a reproducible CI workflow."),
    "dependencies": (("Cargo.lock", "package-lock.json", "pnpm-lock.yaml", "uv.lock", "poetry.lock", "go.sum"), "Pin dependencies or document why no lockfile is needed."),
    "license": (("LICENSE*", "COPYING*"), "Add explicit licensing information."),
    "contributing": (("CONTRIBUTING*", ".github/CONTRIBUTING*"), "Document contribution and verification steps."),
}


def readiness(repo, sha):
    records = trees(repo, sha)
    result = []
    for key, (patterns, action) in CATEGORIES.items():
        matches = [dict(path=p, blob=m[2]) for p, m in records.items()
                   if m[0] in ("100644", "100755") and any(fnmatch.fnmatchcase(p, pat) for pat in patterns)]
        result.append(dict(category=key, state="observed" if matches else "unknown",
                           anchors=matches[:5], total=len(matches), next_step=action,
                           execution="unknown" if key in ("build","tests","security","ci") else "not_assessed"))
    return dict(schema=1, commit=sha, source="committed_git_tree", inspector_version=1,
                commit_time=int(git(repo,"show","-s","--format=%ct",sha).strip()), categories=result)


def diff(repo, base, head, include_hunks=False):
    before, after = trees(repo, base), trees(repo, head)
    rows = []
    # Git emits its own quoted paths without -z; never guess how to unquote them.
    git_options = ["-c", "diff.algorithm=myers", "--literal-pathspecs", "diff",
                   "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color"]
    raw = git(repo, *git_options, "--numstat", "-z", base, head, "--")
    hunks_bytes = 0
    for part in raw.split(b"\0"):
        if not part:
            continue
        a, d, p = part.split(b"\t", 2)
        path = p.decode("utf-8")
        old, new = before.get(path), after.get(path)
        require(old or new, "diff references unknown path")
        row = dict(path=path, before=old[2] if old else None, after=new[2] if new else None,
                   additions=int(a) if a != b"-" else None, deletions=int(d) if d != b"-" else None)
        if include_hunks:
            # Browser view is redacted by default for credential-like file names.
            secret = any(s in path.lower() for s in (".env", ".pem", ".key", "credential", "secret", ".p12"))
            if secret or a == b"-" or len(rows) >= 50 or hunks_bytes >= 240000:
                row["omitted"] = "Sensitive, binary, or display limit."
            else:
                patch = git(repo, *git_options, "--unified=3", base, head, "--", path)
                excerpt = patch[:min(16384, 240000 - hunks_bytes)]
                hunks_bytes += len(excerpt)
                row["hunks"] = excerpt.decode("utf-8", errors="replace")
                row["truncated"] = len(excerpt) != len(patch)
        rows.append(row)
    return dict(base=base, head=head, files=rows)
