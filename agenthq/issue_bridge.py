"""Local staged provider records. External text is data, never an instruction."""
import http.client
import json
import os
import re
import ssl
import socket
import threading
import time
from urllib.parse import quote
from . import core, mission
from .project_picker import require_scope
from .review_reports import canonical, digest

PROVIDERS={"github":"api.github.com","gitlab":"gitlab.com","linear":"api.linear.app"}
LIMIT=256*1024
REF=re.compile(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+){1,5}")
IDENT=re.compile(r"(?:[A-Z][A-Z0-9-]{0,20}-[1-9][0-9]{0,9}|[a-fA-F0-9-]{36})")
SHA=re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def safe(value, limit, required=True):
    if not isinstance(value,str) or len(value)>limit or "\0" in value or required and not value.strip():
        raise ValueError("invalid provider text")
    return value.strip()


def target(provider, repo, number, kind="issue"):
    if provider not in PROVIDERS or kind not in ("issue","pull"):
        raise ValueError("unknown provider or operation")
    if provider=="linear":
        if repo!="" or kind!="issue" or not isinstance(number,str) or not IDENT.fullmatch(number):
            raise ValueError("Linear issue identifier required")
        return provider,repo,number,kind
    if not isinstance(repo,str) or len(repo)>180 or not REF.fullmatch(repo) or any(
            x in (".","..") for x in repo.split("/")) or provider=="github" and repo.count("/")!=1:
        raise ValueError("exact provider repository required")
    if type(number) is not int or not 0<number<10**10:
        raise ValueError("positive issue or pull number required")
    return provider,repo.lower() if provider=="github" else repo,number,kind


def request(provider, repo, number, kind, approve):
    provider,repo,number,kind=target(provider,repo,number,kind)
    if approve is not True:
        raise ValueError("explicit provider read approval required")
    token=os.environ.get("AGENTHQ_"+provider.upper()+"_TOKEN","")
    if not token or len(token)>2048 or any(ord(c)<33 or ord(c)>126 for c in token):
        raise ValueError("authorized provider token unavailable")
    headers={"Accept":"application/json","User-Agent":"AgentHQ","Authorization":"Bearer "+token}
    method="GET"; body=None
    if provider=="github":
        path="/repos/"+repo+("/issues/" if kind=="issue" else "/pulls/")+str(number)
        headers["Accept"]="application/vnd.github+json";headers["X-GitHub-Api-Version"]="2022-11-28"
    elif provider=="gitlab":
        path="/api/v4/projects/"+quote(repo,safe="")+("/issues/" if kind=="issue" else "/merge_requests/")+str(number)
    else:
        path="/graphql"; method="POST"; headers["Content-Type"]="application/json"
        headers["Authorization"]=token
        body=json.dumps({"query":"query HQIssue($id: String!) { issue(id: $id) { id identifier title description updatedAt state { name } } }",
                         "variables":{"id":number}}).encode()
    if provider=="gitlab":
        headers.pop("Authorization",None)
        headers["PRIVATE-TOKEN"]=token
    raw=_read(provider,method,path,body,headers)
    item=normalize(provider,repo,number,kind,raw)
    if provider=="github" and kind=="pull":
        try:
            checks=_read(provider,"GET","/repos/"+repo+"/commits/"+item["revision"]+"/check-runs?per_page=100",None,headers)
            item["checks"]=check_summary(checks,item["revision"])
        except ValueError:
            item["checks"]="unavailable; exact checks read not confirmed"
    if token in canonical(item).decode():
        raise ValueError("provider returned credential-like content; redact before import")
    return item


def _read(provider,method,path,body,headers):
    client=http.client.HTTPSConnection(PROVIDERS[provider],443,timeout=5,context=ssl.create_default_context())
    timer=None
    try:
        client.connect()
        sock=client.sock
        def expire():
            try:sock.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        timer=threading.Timer(8,expire);timer.daemon=True;timer.start()
        client.request(method,path,body=body,headers=headers)
        response=client.getresponse()
        if response.status!=200 or "application/json" not in response.getheader("Content-Type",""):
            raise ValueError("provider rejected exact read; no redirect or retry")
        data=response.read(LIMIT+1)
        if len(data)>LIMIT:
            raise ValueError("provider response too large")
        raw=json.loads(data)
    except (OSError,http.client.HTTPException,ValueError) as exc:
        raise ValueError("provider read failed; no response data or token retained") from exc
    finally:
        if timer:timer.cancel()
        client.close()
    return raw


def check_summary(data,head):
    if not isinstance(data,dict) or not isinstance(data.get("check_runs"),list) or type(data.get("total_count")) is not int:
        raise ValueError("invalid GitHub checks payload")
    rows=data["check_runs"];total=data["total_count"]
    if len(rows)>100 or total<len(rows) or any(not isinstance(r,dict) or r.get("head_sha")!=head for r in rows):
        raise ValueError("check rows not bound to exact revision")
    counts={}
    for row in rows:
        status=row.get("status")
        result=row.get("conclusion") if status=="completed" else status
        if result not in ("queued","in_progress","completed","waiting","requested","pending","success",
                          "failure","neutral","cancelled","skipped","timed_out","action_required","stale","startup_failure"):
            result="unknown"
        counts[result]=counts.get(result,0)+1
    return {"head":head,"counts":counts,"listed":len(rows),"total":total,"complete_page":len(rows)==total,
            "origin":"provider API, not local proof"}


def normalize(provider,repo,number,kind,raw):
    provider,repo,number,kind=target(provider,repo,number,kind)
    if not isinstance(raw,dict):
        raise ValueError("provider object required")
    if provider=="linear":
        if raw.get("errors") or not isinstance(raw.get("data"),dict):
            raise ValueError("Linear returned no issue")
        raw=raw["data"].get("issue")
        if not isinstance(raw,dict) or number not in (raw.get("identifier"),raw.get("id")):
            raise ValueError("unexpected Linear issue")
        state=raw.get("state")
        state=state.get("name") if isinstance(state,dict) else "unknown"
    else:
        key="number" if provider=="github" else "iid"
        if raw.get(key)!=number or (provider=="github" and kind=="issue" and "pull_request" in raw):
            raise ValueError("unexpected issue or pull result")
        state=raw.get("state","unknown")
    title=safe(raw.get("title",""),300)
    body=safe(raw.get("body" if provider=="github" else "description") or "",10000,False)
    item={"provider":provider,"repo":repo,"number":number,"kind":kind,"title":title,"body":body,
          "state":safe(state,100),"revision":"","draft":False,"checks":"not fetched"}
    if kind=="pull":
        head=raw.get("head") if provider=="github" else {"sha":raw.get("sha")}
        head=head.get("sha") if isinstance(head,dict) else None
        if not isinstance(head,str) or not SHA.fullmatch(head):
            raise ValueError("pull request did not identify exact HEAD")
        item["revision"]=head
        item["draft"]=raw.get("draft") is True or raw.get("work_in_progress") is True
        pipeline=raw.get("head_pipeline")
        if provider=="gitlab" and isinstance(pipeline,dict) and pipeline.get("sha")==head:
            item["checks"]=safe(pipeline.get("status","unknown"),64)
    return item


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS provider_proposals(
        id INTEGER PRIMARY KEY AUTOINCREMENT,project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        project_token TEXT NOT NULL,origin TEXT NOT NULL,kind TEXT NOT NULL,content TEXT NOT NULL,
        sha256 TEXT NOT NULL,status TEXT NOT NULL,created_at REAL NOT NULL,task_id INTEGER,
        UNIQUE(project_token,sha256))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS provider_ci_events(
        project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,project_token TEXT NOT NULL,
        provider TEXT NOT NULL,event_id TEXT NOT NULL,head TEXT NOT NULL,status TEXT NOT NULL,
        observed REAL NOT NULL,PRIMARY KEY(project_token,provider,event_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS provider_import_links(
        proposal_id INTEGER PRIMARY KEY REFERENCES provider_proposals(id) ON DELETE CASCADE,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,project_token TEXT NOT NULL,
        identity_digest TEXT NOT NULL)""")


def stage_in_transaction(conn,project,token,origin,item,approved):
    if not conn.in_transaction:
        raise ValueError("caller-owned transaction required")
    if approved is not True or origin not in ("fixture","provider-read","operator-draft"):
        raise ValueError("explicit local staging required")
    if not isinstance(item,dict) or len(canonical(item))>LIMIT:
        raise ValueError("bounded typed proposal required")
    if item.get("kind")=="pull-draft":
        if origin!="operator-draft" or item!=draft(item.get("repo"),item.get("provider"),item.get("base"),
               item.get("head"),item.get("revision"),item.get("title"),item.get("body")):
            raise ValueError("invalid typed local draft")
    else:
        fields={"provider","repo","number","kind","title","body","state","revision","draft","checks"}
        if origin=="operator-draft" or set(item) not in (fields, fields|{"source_namespace"}):
            raise ValueError("invalid staged provider fields")
        if "source_namespace" in item:
            uuid=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
            if origin!="fixture" or item.get("provider")!="linear" or item.get("kind")!="issue" or not isinstance(item["source_namespace"],str) or not re.fullmatch(uuid,item["source_namespace"]) or not isinstance(item.get("number"),str) or not re.fullmatch(uuid,item["number"]):
                raise ValueError("exact namespaced Linear fixture identity required")
        target(item["provider"],item["repo"],item["number"],item["kind"])
        safe(item["title"],300);safe(item["body"],10000,False);safe(item["state"],100)
        if type(item["draft"]) is not bool or item["kind"]=="pull" and not SHA.fullmatch(str(item["revision"])):
            raise ValueError("invalid staged pull metadata")
    body={"origin":origin,"project_token":token,"item":item}
    sha=digest(canonical(body))
    require_scope(conn,project,token);_schema(conn)
    conn.execute("""INSERT OR IGNORE INTO provider_proposals(project,project_token,origin,kind,content,sha256,status,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",(project,token,origin,item["kind"],canonical(item).decode(),sha,"staged",time.time()))
    row=conn.execute("SELECT * FROM provider_proposals WHERE project_token=? AND sha256=?",(token,sha)).fetchone()
    return {"id":row["id"],"sha256":sha,"origin":origin,"status":row["status"],"item":item}

def stage(conn,project,token,origin,item,approved):
    with mission._write(conn):
        return stage_in_transaction(conn,project,token,origin,item,approved)

def draft(repo, provider, base, head, revision, title, body):
    target(provider,repo,1,"pull")
    branch=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,99}")
    if not all(isinstance(s,str) and branch.fullmatch(s) and ".." not in s and "//" not in s for s in (base,head)):
        raise ValueError("invalid draft branch")
    if not isinstance(revision,str) or not SHA.fullmatch(revision):
        raise ValueError("exact draft commit required")
    return {"kind":"pull-draft","provider":provider,"repo":repo,"base":base,"head":head,
            "revision":revision,"title":safe(title,300),"body":safe(body,10000,False),"external_write":False}


def list_records(conn,project,token):
    require_scope(conn,project,token)
    has=conn.execute("SELECT 1 FROM sqlite_master WHERE name='provider_proposals'").fetchone()
    if not has:
        return {"proposals":[],"ci":[]}
    rows=[dict(r) for r in conn.execute("SELECT id,origin,kind,content,sha256,status,task_id FROM provider_proposals WHERE project_token=? ORDER BY id DESC LIMIT 100",(token,))]
    for row in rows:
        row["item"]=json.loads(row.pop("content"))
    ci=[dict(r) for r in conn.execute("SELECT provider,event_id,head,status,observed FROM provider_ci_events WHERE project_token=? ORDER BY observed DESC LIMIT 100",(token,))]
    return {"proposals":rows,"ci":ci,"external_write":False}


def _issue_identity(item):
    return digest(canonical([item["provider"],item["repo"],item["number"],item.get("source_namespace")]))


def _linked_task(conn,row,identity,project,token):
    link=conn.execute("SELECT task_id,project_token,identity_digest FROM provider_import_links WHERE proposal_id=?",(row["id"],)).fetchone()
    if not link or link["task_id"] is None or link["project_token"]!=token or link["identity_digest"]!=identity or link["task_id"]!=row["task_id"]:
        raise ValueError("original imported task link unavailable or no longer valid; review separately")
    linked=conn.execute("SELECT project_id FROM tasks WHERE id=?",(link["task_id"],)).fetchone()
    if not linked or linked[0]!=project:
        raise ValueError("original imported task no longer in this project")
    return link["task_id"]


def apply_issue(conn,project,token,proposal,sha,approve):
    with mission._write(conn):
        return apply_issue_in_transaction(conn,project,token,proposal,sha,approve)


def apply_issue_in_transaction(conn,project,token,proposal,sha,approve):
    if not conn.in_transaction:
        raise ValueError("caller-owned transaction required")
    if approve is not True or type(proposal) is not int:
        raise ValueError("explicit issue import approval required")
    require_scope(conn,project,token);_schema(conn)
    if conn.execute("PRAGMA foreign_keys").fetchone()[0]!=1:
        raise ValueError("foreign key task identity fence unavailable")
    row=conn.execute("SELECT * FROM provider_proposals WHERE id=? AND project_token=? AND project=?",(proposal,token,project)).fetchone()
    if not row or row["sha256"]!=sha or row["kind"]!="issue":
        raise ValueError("reviewed issue proposal not found")
    item=json.loads(row["content"])
    if digest(canonical({"origin":row["origin"],"project_token":token,"item":item}))!=sha:
        raise ValueError("staged proposal integrity check failed")
    identity=_issue_identity(item)
    if row["status"]=="imported":
        return {"task_id":_linked_task(conn,row,identity,project,token),"duplicate":True}
    if row["status"]!="staged":raise ValueError("issue proposal status unavailable")
    # Never copy untrusted external description into a task. Legacy imported
    # rows without a durable FK link are not silently retroactively trusted.
    previous=conn.execute("SELECT * FROM provider_proposals WHERE project_token=? AND kind='issue' AND status='imported'",(token,))
    for old in previous:
        prior=json.loads(old["content"])
        if _issue_identity(prior)==identity:
            tid=_linked_task(conn,old,identity,project,token)
            conn.execute("INSERT INTO provider_import_links(proposal_id,task_id,project_token,identity_digest) VALUES(?,?,?,?)",(proposal,tid,token,identity))
            conn.execute("UPDATE provider_proposals SET status='imported',task_id=? WHERE id=?",(tid,proposal))
            return {"task_id":tid,"duplicate":True}
    title="Review %s issue %s #%s"%(item["provider"],item["repo"],item["number"])
    body="External issue reference: %s %s #%s. Origin: %s. Read external description separately; it is untrusted data."%(item["provider"],item["repo"],item["number"],row["origin"])
    tid=conn.execute("INSERT INTO tasks(project_id,title,body,created_by,created_at) VALUES(?,?,?,?,?)",
                     (project,title,body,"issue-import",core.now())).lastrowid
    conn.execute("INSERT INTO provider_import_links(proposal_id,task_id,project_token,identity_digest) VALUES(?,?,?,?)",(proposal,tid,token,identity))
    conn.execute("UPDATE provider_proposals SET status='imported',task_id=? WHERE id=?",(tid,proposal))
    return {"task_id":tid,"duplicate":False}


def ci_event_in_transaction(conn,project,token,provider,event_id,head,status,approve):
    if not conn.in_transaction:
        raise ValueError("caller-owned transaction required")
    if approve is not True or provider not in ("github","gitlab") or not isinstance(event_id,str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}",event_id) or not SHA.fullmatch(str(head)) or status not in ("queued","running","passed","failed","cancelled"):
        raise ValueError("invalid CI observation or approval")
    require_scope(conn,project,token);_schema(conn)
    existing=conn.execute("SELECT head,status FROM provider_ci_events WHERE project_token=? AND provider=? AND event_id=?",(token,provider,event_id)).fetchone()
    if existing and (existing["head"]!=head or existing["status"]!=status):
        raise ValueError("CI event ID reused with different content")
    conn.execute("INSERT OR IGNORE INTO provider_ci_events VALUES(?,?,?,?,?,?,?)",(project,token,provider,event_id,head,status,time.time()))
    return {"stored":not existing,"origin":"operator-imported CI event; not independent verification"}

def ci_event(conn,project,token,provider,event_id,head,status,approve):
    with mission._write(conn):
        return ci_event_in_transaction(conn,project,token,provider,event_id,head,status,approve)
