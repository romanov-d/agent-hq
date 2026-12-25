"""CLI boundary for the advisory project policy. Input files are trusted operator choices."""
import json
import os
import stat

from .policy import Invalid, denied, evaluate, need


def pairs(items):
    result = {}
    for key, value in items:
        need(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def read_input(name):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_size <= 65536, "unsupported_input")
        raw = stream.read(65537)
        need(len(raw) <= 65536, "input_too_large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)


def run(args):
    try:
        result = evaluate(args.root, read_input(args.rules), read_input(args.plan), args.reviewed_digest)
    except Invalid as exc:
        result = denied(str(exc))
    except (OSError, ValueError, RecursionError, AttributeError):
        result = denied("unreadable_or_invalid_json")
    if args.format == "html":
        from .policy_report import render
        print(render(result))
    else:
        print(json.dumps(result, sort_keys=True))
    return {"allow": 0, "ask": 1, "deny": 2}[result["decision"]]


def parsers(sub):
    cmd = sub.add_parser("policy", help="explain a local action without executing it")
    mode = cmd.add_subparsers(dest="policy_cmd", required=True)
    p = mode.add_parser("explain", aliases=["dry-run"], help="dry-run one explicit proposal")
    p.add_argument("--root", required=True, help="absolute project directory")
    p.add_argument("--rules", required=True, help="operator-reviewed local rules JSON")
    p.add_argument("--plan", required=True, help="single-action proposal JSON")
    p.add_argument("--reviewed-digest", help="digest you inspected; not a permission token")
    p.add_argument("--format", choices=("json", "html"), default="json", help="local report format")
    p.set_defaults(policy_handler=run)
