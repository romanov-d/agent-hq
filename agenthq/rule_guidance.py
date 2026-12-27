"""Opt-in exact stack and published-profile guidance; not activation or execution."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

from . import agent_cli, artifact_workbench as git, dashboard_catalog, qa_receipts, registry, rule_library as lib, runtime_manifest, stack_detection

SCHEMA="agenthq.project-guidance/1"
MAX_PACKET=512*1024

def _registration(conn,pid,token):
    return qa_receipts.registration(conn,pid,token)

def _current(conn,pid,token,commit):
    budget=git._budget();root,identity=git._scope(conn,pid,token,budget)
    exact=git._commit(root,commit,budget)
    lib.need(git._head(root,budget)==exact,"Current project HEAD changed; review again")
    return root,identity

def _again(conn,pid,token,commit,root,identity,registration,store):
    revision=git._revision(conn,pid,token,root,identity,commit,git._budget())
    lib.need(revision["stale"] is False and _registration(conn,pid,token)==registration and
             runtime_manifest._store_identity(conn)==store,"Project or current HEAD changed; review again")

def stack_report(conn,pid,token,commit,manual_override=None):
    """Bound the detected/manual suggestion list to this exact registration."""
    with lib._read(conn):
        reg=_registration(conn,pid,token);store=runtime_manifest._store_identity(conn)
        report=stack_detection.detect(conn,pid,token,commit,manual_override=manual_override)
        by={t["id"]:t for t in lib.curated_templates()}
        selected=[{"id":s["id"],"digest":by[s["id"]]["digest"],"version":by[s["id"]]["version"]}
                  for s in report["suggested_playbooks"]]
        lib.need(_registration(conn,pid,token)==reg and runtime_manifest._store_identity(conn)==store,
                 "Project registration changed")
        binding={"registration":reg,"store_digest":store,"commit":report["commit"],
                 "detection_digest":report["detection_digest"],"templates":selected}
        return dict(report,selection_review_digest=lib._digest(binding),
                    selection_available=report["stale"] is False,selected_templates=selected)

def fork_stack_template(conn,pid,token,commit,manual_override,detection_digest,selection_review_digest,
                        template_id,template_digest,rule_id,version,*,allow_fork=False):
    """Current scoped suggestion → actual local draft; no automatic publication."""
    lib._allow(allow_fork)
    lib._match(detection_digest,lib._SHA,"Exact detected stack digest required")
    lib._match(selection_review_digest,lib._SHA,"Exact stack selection digest required")
    with lib._write(conn):
        root,identity=_current(conn,pid,token,commit);reg=_registration(conn,pid,token)
        store=runtime_manifest._store_identity(conn)
        report=stack_report(conn,pid,token,commit,manual_override)
        lib.need(report["selection_available"] and report["detection_digest"]==detection_digest and
                 report["selection_review_digest"]==selection_review_digest,
                 "Stack selection changed; review again")
        choice=next((x for x in report["selected_templates"] if x["id"]==template_id and x["digest"]==template_digest),None)
        lib.need(choice is not None,"This template is not in the reviewed suggestion list")
        data=lib._new_draft(conn,pid,lib._scope(conn,pid,token),
                            lib._template_bundle(template_id,template_digest,rule_id,version))
        _again(conn,pid,token,commit,root,identity,reg,store)
        return dict(data,stack_selection={"commit":commit,"detection_digest":detection_digest,
                    "selection_review_digest":selection_review_digest,"basis":"manual_unverified" if manual_override is not None else "committed_manifest"})

def _packet(conn,pid,token,profile_id,version,expected_digest,commit):
    lib._match(expected_digest,lib._SHA,"Exact published profile digest required")
    root,identity=_current(conn,pid,token,commit);reg=_registration(conn,pid,token)
    store=runtime_manifest._store_identity(conn);sh=lib._scope(conn,pid,token)
    _,profile,archived=lib._version_row(conn,pid,sh,profile_id,version)
    lib.need(not archived and profile["manifest"]["kind"]=="profile" and
             profile["manifest"]["manifest_digest"]==expected_digest,"Published profile changed or archived")
    pins=lib._profile_refs(conn,pid,sh,profile,strict=True)
    by=registry.catalog();rules=[];summary=[]
    for pin in pins:
        use={k:pin[k] for k in ("source","ref","version","digest")}
        if pin["source"]=="bundled":
            item=by[pin["ref"]]
            raw=dashboard_catalog.read_packaged(("skills",item["name"],"SKILL.md"),16384)
            lib.need(raw is not None and lib._hash(raw)==item["content_sha256"],"Bundled skill content changed")
            files={"SKILL.md":raw.decode("utf-8")}
            bundle=dict(use,kind="skill",license=item["license"],content_sha256=item["content_sha256"],
                        provenance="bundled_exact_bytes",files=files)
        else:
            _,stored,entry_archived=lib._version_row(conn,pid,sh,pin["ref"],pin["version"])
            manifest=stored["manifest"]
            lib.need(not entry_archived and manifest["kind"] in ("skill","rule") and manifest["manifest_digest"]==pin["digest"],
                     "Selected published rule changed or archived")
            bundle=dict(use,kind=manifest["kind"],license=manifest["license"],
                        manifest=manifest,files=stored["files"],provenance="local_published_version")
        size=sum(len(v.encode("utf-8")) for v in bundle["files"].values())
        summary.append(dict(use,kind=bundle["kind"],license=bundle["license"],bytes=size,
                            content_digest=lib._digest(bundle["files"])))
        rules.append(bundle)
    packet={"schema":SCHEMA,"project_id":pid,"commit":commit,"registration":reg,
            "profile":profile,"rules":rules,"scope":"explicit_selected_published_profile",
            "activation_performed":False,"execution_authorized":False,"provider_consumption_verified":False}
    raw=lib._canonical(packet);lib.need(len(raw)<=MAX_PACKET,"Selected guidance exceeds bounded export size")
    packet_digest=lib._hash(raw)
    review={"project_id":pid,"registration":reg,"commit":commit,
            "profile_id":profile_id,"profile_version":version,"profile_digest":expected_digest,
            "rules":summary,"packet_sha256":packet_digest,"packet_bytes":len(raw)}
    binding={"review":review,"store_digest":store}
    review.update(review_digest=lib._digest(binding),activation_performed=False,execution_authorized=False,
                  provider_consumption_verified=False,exported=False)
    _again(conn,pid,token,commit,root,identity,reg,store)
    return review,packet

def preview_export(conn,pid,token,profile_id,version,expected_digest,commit):
    with lib._read(conn):
        return _packet(conn,pid,token,profile_id,version,expected_digest,commit)[0]

def export_guidance(conn,pid,token,profile_id,version,expected_digest,commit,reviewed_digest,*,allow_export=False):
    lib._allow(allow_export)
    lib._match(reviewed_digest,lib._SHA,"Reviewed guidance digest required")
    with lib._read(conn):
        review,packet=_packet(conn,pid,token,profile_id,version,expected_digest,commit)
        lib.need(review["review_digest"]==reviewed_digest,"Guidance export review changed")
        return {"project_id":pid,"review_digest":reviewed_digest,"packet_sha256":review["packet_sha256"],
                "packet":packet,"exported":True,"activation_performed":False,"execution_authorized":False,
                "provider_consumption_verified":False}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace-db",required=True);p.add_argument("--profile",required=True)
    p.add_argument("--version",required=True);p.add_argument("--profile-digest",required=True)
    p.add_argument("--commit",required=True);p.add_argument("--review-digest",help="explicit opt-in export of previewed exact guidance")
    a=p.parse_args(argv)
    try:
        db=Path(a.workspace_db);st=db.lstat()
        lib.need(db.is_absolute() and db.resolve(strict=True)==db and stat.S_ISREG(st.st_mode) and
                 st.st_uid==os.getuid() and st.st_nlink==1,"Select an existing owner-controlled workspace")
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=.5)) as conn:
            conn.row_factory=sqlite3.Row;conn.execute("PRAGMA query_only=ON");conn.execute("PRAGMA trusted_schema=OFF")
            root=agent_cli._selected_root(Path.cwd(),conn);project=agent_cli._project(conn,root)
            base=(conn,project["id"],project["scope_token"],a.profile,a.version,a.profile_digest,a.commit)
            result=export_guidance(*base,a.review_digest,allow_export=True) if a.review_digest else preview_export(*base)
            now=db.lstat();lib.need((now.st_dev,now.st_ino)==(st.st_dev,st.st_ino),"Workspace changed")
        print(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2));return 0
    except (ValueError,TypeError,OSError,RuntimeError,sqlite3.Error):
        print("Guidance export unavailable or exact reviewed scope refused.",file=sys.stderr);return 2

if __name__=="__main__":
    raise SystemExit(main())
