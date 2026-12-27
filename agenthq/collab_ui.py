"""Strict dashboard allowlist. No connector network or model calls."""
from . import review_queue as review, issue_bridge as issues, doc_index


def action(conn,a):
    op=a["action"]
    fields={
      "collab_queue":(),"collab_review":("attempt",),
      "collab_decide":("attempt","role","actor","decision","comment","packet_sha","state_digest","approved"),
      "collab_repair":("attempt","state_digest","approved"),
      "collab_providers":(),"collab_fixture":("provider","repo","number","kind","raw","approved"),
      "collab_issue_apply":("proposal","sha","approved"),
      "collab_draft":("provider","repo","base","head","revision","title","body","approved"),
      "collab_ci":("provider","event_id","head","status","approved"),
      "collab_docs":("base","head")}
    if op not in fields or set(a)!={"action","project_id","project_token",*fields[op]}:
        raise ValueError("unexpected collaboration action or fields")
    p,token=a["project_id"],a["project_token"]
    vals={k:a[k] for k in fields[op]}
    if op=="collab_queue":return review.queue(conn,p,token)
    if op=="collab_review":return review.inspect(conn,p,token,a["attempt"])
    if op=="collab_decide":
        vals["aid"]=vals.pop("attempt")
        return review.decide(conn,p,token,**vals)
    if op=="collab_repair":
        return review.repair(conn,p,token,a["attempt"],a["state_digest"],a["approved"])
    if op=="collab_providers":return issues.list_records(conn,p,token)
    if op=="collab_fixture":
        item=issues.normalize(a["provider"],a["repo"],a["number"],a["kind"],a["raw"])
        return issues.stage(conn,p,token,"fixture",item,a["approved"])
    if op=="collab_issue_apply":
        return issues.apply_issue(conn,p,token,a["proposal"],a["sha"],a["approved"])
    if op=="collab_draft":
        item=issues.draft(a["repo"],a["provider"],a["base"],a["head"],a["revision"],a["title"],a["body"])
        return issues.stage(conn,p,token,"operator-draft",item,a["approved"])
    if op=="collab_ci":
        params={k:vals[k] for k in ("provider","event_id","head","status")}
        return issues.ci_event(conn,p,token,**params,approve=a["approved"])
    if op=="collab_docs":
        return doc_index.scoped(conn,p,token,**vals)
    raise ValueError("unsupported operation")
