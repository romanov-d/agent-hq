"""Static, private preflight report, with no executable scripts or remote assets."""
from datetime import datetime, timezone
from html import escape
import json
from string import Template


WHY = {
    "rule_deny": "A deny rule matched. The proposal is blocked.",
    "rule_ask": "A matching rule requires human review. A digest cannot override it.",
    "rule_allow": "The reviewed proposal matches the current allow rule.",
    "no_matching_rule": "No rule matched this exact action. It needs a decision.",
    "exact_review_required": "The rules allow this proposal, but no exact prior review was supplied.",
    "review_digest_mismatch": "The prior review no longer matches. It does not apply to this proposal.",
    "expired_or_invalid_review_window": "The proposal expired or its review window is invalid.",
    "project_mismatch": "The project selected by the operator does not match the proposal or rules.",
    "invalid_path": "A path is not a supported project-relative path.",
    "symlink_not_supported": "A path contains a symbolic link. Its scope was not accepted.",
    "unsupported_file_type": "The target is not a single-linked regular file.",
    "unsupported_operation": "This tool and action have no policy grammar.",
    "unsupported_argv": "The arguments do not match a supported command form.",
    "invalid_fields": "The proposal or rules document is missing fields or has unknown fields.",
    "missing_path": "A required target or parent directory does not exist.",
    "nested_git_root": "This working directory selects a different Git checkout.",
}


def text(value):
    return escape(str(value), quote=True)


def field(label, value):
    return "<div><dt>{}</dt><dd>{}</dd></div>".format(text(label), text(value))


def render(result):
    decision = result["decision"]
    label, symbol = {"allow": ("Allow", "✓"), "ask": ("Needs review", "?"),
                     "deny": ("Deny", "×")}[decision]
    reason = result["reason"]
    explanation = WHY.get(reason, "The proposal could not be validated. No action was taken.")
    scope, plan = result.get("scope"), result.get("proposal")
    if scope and plan:
        fields = [("Project", scope["project"]), ("Working directory (project-relative)", scope["cwd"]),
                  ("Operation", plan["tool"] + " / " + plan["action"]),
                  ("Target (project-relative)", plan["path"] if plan["path"] is not None else "Not applicable"),
                  ("Exact argv", json.dumps(plan["argv"], ensure_ascii=True)),
                  ("Review expires (UTC)", datetime.fromtimestamp(plan["expires_at"], timezone.utc).isoformat())]
        details = "<dl>" + "".join(field(k, v) for k, v in fields) + "</dl>"
    else:
        details = "<p>The scope or proposal was not validated. Input values are withheld.</p>"
    evidence = "".join(field(k, v) for k, v in [
        ("Reason", reason), ("Rules before review", result.get("policy_decision", "Not evaluated")),
        ("Matched rule IDs", ", ".join(result["matched_rules"]) or "None"),
        ("Exact proposal digest", result.get("digest") or "Not issued")])
    return Template('''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Policy preflight · Agent HQ</title><style>
:root{color-scheme:light dark;--bg:#f4f4f2;--panel:#fff;--fg:#202120;--muted:#595c5e;
--ink:#3956bc;--deny:#ad2c2d;--ask:#8a4c02;--allow:#1d6d43;--deny-bg:#fbeceb;--ask-bg:#fcf1d8;--allow-bg:#e4f3e8} @media(prefers-color-scheme:dark){
:root{--bg:#161819;--panel:#212426;--fg:#f0f0ee;--muted:#bdc0bf;--ink:#9fbbff;
--deny:#ffb4a9;--ask:#edbd6b;--allow:#87dfac;--deny-bg:#422d2d;--ask-bg:#3e3726;--allow-bg:#273b30}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{width:min(50rem,100%);margin:auto;padding:clamp(1rem,4vw,2.4rem)}header{display:flex;align-items:center;gap:.55rem;font-size:.88rem;color:var(--muted)}
.brand{display:inline-flex;align-items:center;gap:.4rem;font-weight:700;color:var(--fg)}.brand svg{width:18px;height:18px;color:var(--ink)}
h1{font-size:clamp(1.7rem,5vw,2.7rem);line-height:1.1;margin:.7rem 0 1.1rem}
h2{font-size:1.05rem;margin:.5rem 0}.panel,details{background:var(--panel);padding:clamp(1rem,3vw,1.65rem);
margin:1rem 0;border-radius:.9rem}.out{display:inline-flex;align-items:center;gap:.4rem;font-weight:700;font-size:1rem;padding:.3rem .65rem;border-radius:999px;margin-bottom:.3rem}.ask{color:var(--ask);background:var(--ask-bg)}
.allow{color:var(--allow);background:var(--allow-bg)}.deny{color:var(--deny);background:var(--deny-bg)}p{margin:.5rem 0}.sub{color:var(--muted)}
dl,dd{margin:0}dl>div{display:grid;grid-template-columns: minmax(9rem,39%) minmax(0,1fr);gap:.5rem;
margin:.6rem 0}dt{color:var(--muted)}dd{font: .95rem/1.5 ui-monospace,monospace;overflow-wrap:anywhere}
summary{cursor:pointer;font-weight:650}summary:focus-visible{outline:2px solid var(--ink);outline-offset:4px}
@media(max-width:520px){dl>div{grid-template-columns:1fr;gap:0;margin:.9rem 0}}
</style></head><body><main><header><span class="brand"><svg aria-hidden="true" focusable="false" viewBox="0 0 32 32" fill="currentColor"><path d="M2 2H18L24 8V14H18V11L15 8H8V16H2ZM30 30H14L8 24V18H14V21L17 24H24V16H30Z"/></svg>Agent HQ</span><span aria-hidden="true">/</span><span>Policy</span></header><h1>Policy preflight</h1>
<section class="panel" aria-label="Decision"><div class="out $decision"><span aria-hidden="true">$symbol</span> $label</div>
<p>$why</p><p class="sub">Dry run only. Nothing was executed. This is not an OS sandbox.</p></section>
<section class="panel" aria-label="Scope and action"><h2>Scope and exact action</h2>$details</section>
<details><summary>Decision evidence</summary><dl>$evidence</dl></details></main></body></html>''').substitute(decision=decision, symbol=symbol, label=label, why=text(explanation),
                      details=details, evidence=evidence)
