"""Explain a bounded, single-action proposal. Never execute it or issue authority."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time


class Invalid(ValueError):
    """Stable public reason codes only; don't echo untrusted input or file contents."""


def need(test, reason):
    if not test:
        raise Invalid(reason)


def fields(obj, names):
    need(type(obj) is dict and set(obj) == set(names.split()), "invalid_fields")


def project_root(value):
    p = Path(value)
    need(p.is_absolute() and ".." not in p.parts, "invalid_project_root")
    p = p.resolve(strict=True)
    need(p.is_dir() and p.parent != p, "invalid_project_root")
    return p


def parts(value):
    need(type(value) is str and 0 < len(value) <= 1024, "invalid_path")
    if value == ".":
        return ()
    result = value.split("/")
    need(len(result) <= 40 and all(
        re.fullmatch(r"[a-zA-Z0-9._ -]{1,128}", entry) and
        entry not in (".", "..") and entry.lower() not in (".git", ".agenthq", ".agent-hq")
        for entry in result), "invalid_path")
    return tuple(result)


def locate(root, components, kind):
    """lstat every component; deny links, ambiguous spellings and special targets."""
    p = root
    info = p.stat()
    for i, part in enumerate(components):
        parent = p
        p = p / part
        try:
            info = p.lstat()
        except FileNotFoundError:
            need(i == len(components) - 1 and kind == "write", "missing_path")
            return ["new", parent.stat().st_dev, parent.stat().st_ino]
        # Actual spelling matters on case-insensitive macOS; a differently cased
        # input must not skip a case-sensitive path rule. Do not retain entries.
        with os.scandir(parent) as entries:
            need(any(item.name == part for item in entries), "ambiguous_path")
        need(not stat.S_ISLNK(info.st_mode), "symlink_not_supported")
        if i < len(components) - 1:
            need(stat.S_ISDIR(info.st_mode), "not_directory")
    if kind == "dir":
        need(stat.S_ISDIR(info.st_mode), "not_directory")
        return ["dir", info.st_dev, info.st_ino]
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsupported_file_type")
    return ["file", info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


# No shell, interpreters, generic executables, extensible command aliases or
# unclassified argv options. Each new grammar requires its own tests.
GIT_ARGS = {
    "status": (("git", "status", "--short"), ("git", "status", "--short", "--branch")),
    "diff-stat": (("git", "diff", "--no-ext-diff", "--no-textconv", "--stat"),),
}
SHAPES = {("git", name) for name in GIT_ARGS} | {("files", "read"), ("files", "write")}


def operation(tool, action, argv):
    need(type(tool) is str and type(action) is str and (tool, action) in SHAPES,
         "unsupported_operation")
    need(type(argv) is list and len(argv) <= 8 and
         all(type(x) is str and len(x) <= 64 for x in argv), "invalid_argv")
    grammars = GIT_ARGS[action] if tool == "git" else ((),)
    need(tuple(argv) in grammars, "unsupported_argv")


def git_scope(root, cwd):
    """Do not let Git's upward discovery select an unrelated or nested repository.

    Only plain checkouts are in the initial grammar. Linked worktrees, submodules
    and bare repositories use different metadata boundaries: report unsupported.
    """
    base = root / ".git"
    need(stat.S_ISDIR(base.lstat().st_mode), "unsupported_git_root")
    here = root
    for part in cwd:
        here = here / part
        try:
            (here / ".git").lstat()
        except FileNotFoundError:
            continue
        raise Invalid("nested_git_root")


def scope(value, root):
    need(type(value.get("schema")) is int and value["schema"] == 1, "unsupported_schema")
    need(value.get("project") == str(root), "project_mismatch")


def rule_shape(rule):
    fields(rule, "id effect tool action cwd_prefix path_prefix argv")
    need(type(rule["id"]) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", rule["id"]),
         "invalid_rule_id")
    need(rule["effect"] in ("deny", "ask", "allow"), "invalid_effect")
    operation(rule["tool"], rule["action"], rule["argv"])
    cwd_scope = parts(rule["cwd_prefix"])
    if rule["tool"] == "files":
        file_scope = parts(rule["path_prefix"])
    else:
        need(rule["path_prefix"] is None, "invalid_path_scope")
        file_scope = ()
    return cwd_scope, file_scope


def within(path, prefix):
    return path[:len(prefix)] == prefix


def denied(reason):
    return {"schema": 1, "mode": "dry-run", "decision": "deny", "reason": reason,
            "executed": False, "digest": None, "matched_rules": []}


def evaluate(root, policy, plan, reviewed_digest=None, now=None):
    """Return a JSON-safe observation; 'allow' never authorizes or launches a tool."""
    try:
        root = project_root(root)
        fields(policy, "schema project rules")
        fields(plan, "schema project tool action cwd path argv expires_at")
        scope(policy, root)
        scope(plan, root)
        operation(plan["tool"], plan["action"], plan["argv"])
        current_time = int(time.time()) if now is None else now
        expiry = plan["expires_at"]
        need(type(expiry) is int and current_time < expiry <= current_time + 86400,
             "expired_or_invalid_review_window")
        cwd = parts(plan["cwd"])
        cwd_state = locate(root, cwd, "dir")
        if plan["tool"] == "files":
            # 'path' is always project-relative, never interpreted relative to cwd.
            target = parts(plan["path"])
            target_state = locate(root, target, plan["action"])
        else:
            need(plan["path"] is None, "unexpected_path")
            git_scope(root, cwd)
            target, target_state = (), None
        rules = policy["rules"]
        need(type(rules) is list and len(rules) <= 128, "invalid_rules")
        hits, seen = [], set()
        for rule in rules:
            cwd_scope, file_scope = rule_shape(rule)
            need(rule["id"] not in seen, "duplicate_rule")
            seen.add(rule["id"])
            if (plan["tool"], plan["action"], plan["argv"]) != (
                    rule["tool"], rule["action"], rule["argv"]):
                continue
            if within(cwd, cwd_scope) and within(target, file_scope):
                hits.append(rule)
        root_state = root.stat()
        envelope = ["agent-hq-policy-v1", [str(root), root_state.st_dev, root_state.st_ino],
                    policy, plan, cwd_state, target_state]
        raw = json.dumps(envelope, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        digest = hashlib.sha256(raw.encode("ascii")).hexdigest()
        effects = {rule["effect"] for rule in hits}
        policy_decision = ("deny" if "deny" in effects else "ask" if "ask" in effects
                           else "allow" if "allow" in effects else "ask")
        decision = policy_decision
        reason = "rule_" + policy_decision if hits else "no_matching_rule"
        if reviewed_digest is not None and reviewed_digest != digest:
            decision, reason = "deny", "review_digest_mismatch"
        elif policy_decision == "allow" and reviewed_digest is None:
            decision, reason = "ask", "exact_review_required"
        return {"schema": 1, "mode": "dry-run", "decision": decision,
                "policy_decision": policy_decision, "reason": reason,
                "scope": {"project": str(root), "cwd": plan["cwd"]},
                "proposal": {"tool": plan["tool"], "action": plan["action"],
                             "path": plan["path"], "argv": list(plan["argv"]), "expires_at": expiry},
                "executed": False, "digest": digest, "matched_rules": [r["id"] for r in hits]}
    except Invalid as exc:
        return denied(str(exc))
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError):
        return denied("invalid_or_unavailable")
