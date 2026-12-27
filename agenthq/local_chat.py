"""Explicit local project chat ledger and deterministic fixture adapter.

Not a provider client, agent runtime, public endpoint, or credential store.
The local OS owner and selected provider-independent Agent HQ registration
are the trust boundary; no live provider adapter is enabled here.
"""
import argparse
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import time

from . import agent_cli, providers, workspace_context

SCHEMA="agenthq.local-chat/v1"
PROVIDERS=frozenset(providers.NAMES)|{"fixture"}
STATES={"draft","running","completed","failed","cancelled","unavailable"}
HEX=re.compile(r"[a-f0-9]{64}\Z")
ID=re.compile(r"[a-f0-9]{32}\Z")
MAX_MESSAGE=8192
MAX_CONVERSATIONS=32
MAX_TURNS=64


class ChatError(ValueError):
    """Fixed refusal; never echo a prompt, local path or credential."""


def need(ok,reason):
    if not ok:raise ChatError(reason)


def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")


def digest(x):
    return hashlib.sha256(x).hexdigest()


def same(a,b):
    return type(a) is str and type(b) is str and hmac.compare_digest(a,b)


def identifier(x):
    need(type(x) is str and ID.fullmatch(x),"invalid_conversation_or_turn")
    return x


def revision(x):
    need(type(x) is int and 1<=x<2**31,"invalid_revision")
    return x


def text(x,limit):
    need(type(x) is str and x.strip() and len(x.encode("utf-8"))<=limit and
         not any(ord(c)<32 and c not in "\r\n\t" or ord(c)==127 for c in x) and
         not workspace_context._SECRET.search(x),"invalid_or_credential_like_message")
    return x


def adapter_status(provider):
    need(type(provider) is str and provider in PROVIDERS,"unknown_provider")
    return dict(provider=provider,adapter="deterministic_local_fixture" if provider=="fixture" else "not_enabled",
                provider_authorization="not_applicable" if provider=="fixture" else "unverified",
                live_model_execution_enabled=False,ambient_credentials_used=False)


def _scope(workspace,cwd):
    try:
        path=Path(workspace).expanduser()
        before=path.lstat()
        need(path.is_absolute() and path.resolve(strict=True)==path and stat.S_ISREG(before.st_mode) and
             before.st_uid==os.getuid() and before.st_nlink==1,"owner_workspace_required")
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.5)) as conn:
            conn.row_factory=sqlite3.Row;conn.execute("PRAGMA query_only=ON")
            root=agent_cli._selected_root(cwd,conn);p=agent_cli._project(conn,root)
            value=agent_cli._registration_digest(conn,p)
        after=path.lstat()
        need((before.st_dev,before.st_ino)==(after.st_dev,after.st_ino),"workspace_changed")
        return value,root
    except (OSError,sqlite3.Error,ValueError):
        raise ChatError("current_registered_project_unavailable") from None


def _path(value,root):
    path=Path(value).expanduser()
    need(path.is_absolute() and path.parent.resolve(strict=True)==path.parent,"canonical_private_chat_path_required")
    parent=path.parent.lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.getuid() and not parent.st_mode&0o022,"owner_chat_directory_required")
    need(root!=path.parent and root not in path.parents,"chat_store_outside_project_required")
    for folder in path.parents:
        # Never place private conversation bodies within a source Git tree.
        try:(folder/".git").lstat()
        except FileNotFoundError:continue
        raise ChatError("chat_store_outside_git_repository_required")
    return path


def _identity(path):
    info=path.lstat()
    need(path.resolve(strict=True)==path and stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
         info.st_uid==os.getuid() and not info.st_mode&0o077,"private_chat_file_required")
    return digest(canonical([str(path),info.st_dev,info.st_ino]))


def _file_binding(path,scope):
    return digest(canonical([SCHEMA,scope,_identity(path)]))


def initialize(workspace,chat,cwd,*,allow_create=False):
    need(allow_create is True,"explicit_create_store_required")
    registration,root=_scope(workspace,cwd)
    path=_path(chat,root)
    # Only the owner-selected brand-new path; never overwrite/migrate another DB.
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    os.close(fd)
    binding=_file_binding(path,registration)
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=.5)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("CREATE TABLE chat_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            conn.execute("""CREATE TABLE conversations(id TEXT PRIMARY KEY,provider TEXT NOT NULL,title TEXT NOT NULL,
                          revision INTEGER NOT NULL,created_at INTEGER NOT NULL)""")
            conn.execute("""CREATE TABLE turns(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),
                      position INTEGER NOT NULL,message TEXT NOT NULL,message_sha256 TEXT NOT NULL,
                      state TEXT NOT NULL CHECK(state IN ('draft','running','completed','failed','cancelled','unavailable')),
                      created_at INTEGER NOT NULL,finished_at INTEGER,review_digest TEXT,run_hash TEXT,result_json TEXT,error_code TEXT,
                      UNIQUE(conversation_id,position))""")
            conn.executemany("INSERT INTO chat_meta VALUES (?,?)",[("schema",SCHEMA),("binding",binding)])
            need(_scope(workspace,cwd)[0]==registration and _file_binding(path,registration)==binding,"chat_scope_changed")
            conn.commit()
        except BaseException:conn.rollback();raise
    return dict(created=True,provider_execution_enabled=False,scope="exact_current_project",schema=SCHEMA)


class Store:
    def __init__(self,workspace,chat,cwd):
        self.workspace=workspace;self.chat=chat;self.cwd=Path(cwd)

    @contextmanager
    def _transaction(self,write=False):
        registration,root=_scope(self.workspace,self.cwd)
        path=_path(self.chat,root)
        binding=_file_binding(path,registration)
        mode="rw" if write else "ro"
        with closing(sqlite3.connect(path.as_uri()+"?mode="+mode,uri=True,timeout=.5)) as conn:
            conn.row_factory=sqlite3.Row;conn.execute("PRAGMA foreign_keys=ON")
            if not write:conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                rows=dict(conn.execute("SELECT key,value FROM chat_meta"))
                need(rows=={"schema":SCHEMA,"binding":binding},"chat_scope_or_store_changed")
                yield conn,binding
                need(_scope(self.workspace,self.cwd)[0]==registration and _file_binding(path,registration)==binding,"chat_scope_changed")
                if write:conn.commit()
                else:conn.rollback()
            except BaseException:conn.rollback();raise

    @staticmethod
    def _conversation(conn,cid,expected=None):
        row=conn.execute("SELECT * FROM conversations WHERE id=?",(identifier(cid),)).fetchone()
        need(row is not None,"conversation_not_found")
        need(row["provider"] in PROVIDERS,"invalid_stored_provider")
        if expected is not None:need(revision(expected)==row["revision"],"conversation_revision_changed")
        return row

    @staticmethod
    def _turn(conn,cid,tid):
        row=conn.execute("""SELECT t.*,c.provider FROM turns t JOIN conversations c ON c.id=t.conversation_id
                         WHERE t.conversation_id=? AND t.id=?""",(identifier(cid),identifier(tid))).fetchone()
        need(row is not None and row["state"] in STATES,"turn_not_found_or_invalid")
        need(same(row["message_sha256"],digest(text(row["message"],MAX_MESSAGE).encode("utf-8"))),"stored_message_changed")
        state=row["state"];review=row["review_digest"];run_hash=row["run_hash"]
        need(review is None or type(review) is str and HEX.fullmatch(review),"invalid_stored_review")
        need((state=="running")==(type(run_hash) is str and HEX.fullmatch(run_hash) is not None) and
             (run_hash is None or state=="running"),"invalid_stored_run_fence")
        need((state in ("draft","running"))==(row["finished_at"] is None),"invalid_stored_turn_completion")
        need(state!="draft" or review is None,"invalid_stored_draft")
        need(state not in ("running","completed","failed","unavailable") or review is not None,"missing_stored_review")
        need(state not in ("running","completed","failed") or row["provider"]=="fixture","invalid_stored_adapter_state")
        need(state!="unavailable" or row["provider"]!="fixture","invalid_stored_adapter_state")
        return row

    @staticmethod
    def _item(row):
        result=None
        if row["result_json"] is not None:
            try:result=json.loads(row["result_json"])
            except ValueError:raise ChatError("invalid_stored_fixture_result") from None
            need(type(result) is dict and set(result)=={"kind","input_bytes","input_sha256","model_response"} and
                 result["kind"]=="local_fixture_checksum" and result["model_response"] is False and
                 type(result["input_bytes"]) is int and result["input_bytes"]==len(row["message"].encode("utf-8")) and
                 same(result["input_sha256"],row["message_sha256"]) and row["state"]=="completed","invalid_stored_fixture_result")
        need((row["state"]=="completed")==bool(result),"invalid_stored_completion")
        expected_error={"failed":"fixture_failed","unavailable":"adapter_not_enabled"}.get(row["state"])
        need(row["error_code"]==expected_error,"invalid_stored_error")
        return dict(id=row["id"],position=row["position"],state=row["state"],message_sha256=row["message_sha256"],
                    message_bytes=len(row["message"].encode("utf-8")),created_at=row["created_at"],
                    finished_at=row["finished_at"],result=result,error_code=row["error_code"])

    @staticmethod
    def _bump(conn,cid,expected):
        changed=conn.execute("UPDATE conversations SET revision=revision+1 WHERE id=? AND revision=?",(cid,expected)).rowcount
        need(changed==1,"conversation_revision_changed")
        return expected+1

    def new(self,provider,title="Conversation",*,allow_record=False):
        need(allow_record is True,"explicit_record_required")
        status=adapter_status(provider);title=text(title,120)
        with self._transaction(True) as (conn,_):
            need(conn.execute("SELECT count(*) FROM conversations").fetchone()[0]<MAX_CONVERSATIONS,"conversation_limit")
            cid=secrets.token_hex(16)
            conn.execute("INSERT INTO conversations VALUES (?,?,?,?,?)",(cid,provider,title,1,int(time.time())))
            return dict(id=cid,revision=1,title=title,**status)

    def list(self):
        with self._transaction() as (conn,_):
            return [dict(id=row["id"],title=text(row["title"],120),revision=row["revision"],**adapter_status(row["provider"]))
                    for row in conn.execute("SELECT * FROM conversations ORDER BY created_at DESC,id LIMIT ?",(MAX_CONVERSATIONS,))]

    def show(self,cid,*,include_messages=False):
        with self._transaction() as (conn,_):
            row=self._conversation(conn,cid)
            turns=[]
            for item in conn.execute("SELECT * FROM turns WHERE conversation_id=? ORDER BY position LIMIT ?",(cid,MAX_TURNS+1)):
                checked=self._turn(conn,cid,item["id"])
                shown=self._item(checked)
                if include_messages is True:shown["message"]=checked["message"]
                turns.append(shown)
            need(len(turns)<=MAX_TURNS,"turn_limit")
            return dict(id=cid,title=text(row["title"],120),revision=row["revision"],turns=turns,
                        messages_included=include_messages is True,**adapter_status(row["provider"]))

    def send(self,cid,message,*,expected_revision,allow_record=False):
        need(allow_record is True,"explicit_record_required")
        message=text(message,MAX_MESSAGE)
        with self._transaction(True) as (conn,_):
            row=self._conversation(conn,cid,expected_revision)
            need(conn.execute("SELECT 1 FROM turns WHERE conversation_id=? AND state IN ('draft','running')",(cid,)).fetchone() is None,
                 "existing_pending_turn")
            position=conn.execute("SELECT count(*) FROM turns WHERE conversation_id=?",(cid,)).fetchone()[0]+1
            need(position<=MAX_TURNS,"turn_limit")
            tid=secrets.token_hex(16);sha=digest(message.encode("utf-8"))
            conn.execute("""INSERT INTO turns(id,conversation_id,position,message,message_sha256,state,created_at)
                         VALUES(?,?,?,?,?,'draft',?)""",(tid,cid,position,message,sha,int(time.time())))
            rev=self._bump(conn,cid,row["revision"])
            return dict(conversation_id=cid,revision=rev,turn=self._item(self._turn(conn,cid,tid)),provider_dispatched=False)

    def _review(self,conn,binding,cid,tid,expected):
        conv=self._conversation(conn,cid,expected);turn=self._turn(conn,cid,tid)
        need(turn["state"]=="draft","draft_turn_required")
        status=adapter_status(conv["provider"])
        plan=dict(schema=SCHEMA,binding=binding,conversation_id=cid,turn_id=tid,
                  revision=conv["revision"],provider=conv["provider"],message_sha256=turn["message_sha256"],
                  approved_effect="local_fixture_checksum_only" if conv["provider"]=="fixture" else "no_enabled_adapter")
        return dict(conversation_id=cid,turn_id=tid,revision=conv["revision"],message_sha256=turn["message_sha256"],
                    message_bytes=len(turn["message"].encode("utf-8")),review_digest=digest(canonical(plan)),
                    approved_effect=plan["approved_effect"],**status)

    def review(self,cid,tid,*,expected_revision):
        with self._transaction() as (conn,binding):
            return self._review(conn,binding,cid,tid,expected_revision)

    def run(self,cid,tid,*,expected_revision,reviewed_digest,allow_run=False):
        need(allow_run is True,"explicit_run_required")
        need(type(reviewed_digest) is str and HEX.fullmatch(reviewed_digest),"exact_review_digest_required")
        with self._transaction(True) as (conn,binding):
            review=self._review(conn,binding,cid,tid,expected_revision)
            need(same(reviewed_digest,review["review_digest"]),"run_review_changed")
            if review["provider"]!="fixture":
                # No native login/auth/CLI launch: persist the honest terminal error.
                conn.execute("""UPDATE turns SET state='unavailable',review_digest=?,error_code='adapter_not_enabled',finished_at=?
                             WHERE id=?""",(reviewed_digest,int(time.time()),tid))
                rev=self._bump(conn,cid,expected_revision)
                return dict(conversation_id=cid,revision=rev,turn=self._item(self._turn(conn,cid,tid)),provider_dispatched=False)
            nonce=secrets.token_hex(32);fence=digest(nonce.encode("ascii"))
            message=self._turn(conn,cid,tid)["message"]
            conn.execute("UPDATE turns SET state='running',review_digest=?,run_hash=? WHERE id=?",(reviewed_digest,fence,tid))
            running_revision=self._bump(conn,cid,expected_revision)
        # Only this fixed finite deterministic adapter can be invoked.
        # The run fence stays private; project content is bytes, never code.
        try:
            result=_fixture(message)
            code=None
        except Exception:
            result=None;code="fixture_failed"
        with self._transaction(True) as (conn,_):
            conv=self._conversation(conn,cid);turn=self._turn(conn,cid,tid)
            if turn["state"]=="cancelled":
                return dict(conversation_id=cid,revision=conv["revision"],turn=self._item(turn),provider_dispatched=False,
                            late_fixture_result_discarded=True)
            need(conv["revision"]==running_revision and turn["state"]=="running" and same(turn["run_hash"],fence),
                 "fixture_run_fence_changed")
            conn.execute("""UPDATE turns SET state=?,result_json=?,error_code=?,finished_at=?,run_hash=NULL WHERE id=?""",
                         ("completed" if code is None else "failed",canonical(result).decode("ascii") if result is not None else None,
                          code,int(time.time()),tid))
            rev=self._bump(conn,cid,running_revision)
            return dict(conversation_id=cid,revision=rev,turn=self._item(self._turn(conn,cid,tid)),provider_dispatched=False)

    def cancel(self,cid,tid,*,expected_revision,allow_cancel=False):
        need(allow_cancel is True,"explicit_cancel_required")
        with self._transaction(True) as (conn,_):
            conv=self._conversation(conn,cid,expected_revision);turn=self._turn(conn,cid,tid)
            need(turn["state"] in ("draft","running"),"pending_turn_required")
            conn.execute("UPDATE turns SET state='cancelled',run_hash=NULL,finished_at=? WHERE id=?",(int(time.time()),tid))
            rev=self._bump(conn,cid,conv["revision"])
            return dict(conversation_id=cid,revision=rev,turn=self._item(self._turn(conn,cid,tid)),
                        provider_dispatched=False,process_stop_claimed=False)


def _fixture(message):
    raw=message.encode("utf-8")
    return dict(kind="local_fixture_checksum",input_bytes=len(raw),input_sha256=digest(raw),model_response=False)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace-db",required=True);p.add_argument("--chat-db",required=True)
    actions=p.add_subparsers(dest="action",required=True)
    actions.add_parser("init").add_argument("--allow-create-store",action="store_true")
    new=actions.add_parser("new");new.add_argument("--provider",required=True,choices=sorted(PROVIDERS));new.add_argument("--allow-record",action="store_true")
    actions.add_parser("list")
    show=actions.add_parser("show");show.add_argument("conversation");show.add_argument("--include-messages",action="store_true")
    for op in ("send","review","run","cancel"):
        a=actions.add_parser(op);a.add_argument("conversation");a.add_argument("--revision",type=int,required=True)
        if op!="send":a.add_argument("turn")
        if op=="send":a.add_argument("--allow-record",action="store_true")
        if op=="run":
            a.add_argument("--review-digest",required=True);a.add_argument("--allow-run",action="store_true")
        if op=="cancel":a.add_argument("--allow-cancel",action="store_true")
    args=p.parse_args(argv)
    try:
        if args.action=="init":
            out=initialize(args.workspace_db,args.chat_db,Path.cwd(),allow_create=args.allow_create_store)
        else:
            store=Store(args.workspace_db,args.chat_db,Path.cwd());op=args.action
            if op=="new":out=store.new(args.provider,allow_record=args.allow_record)
            elif op=="list":out=store.list()
            elif op=="show":out=store.show(args.conversation,include_messages=args.include_messages)
            elif op=="send":
                need(args.allow_record is True,"explicit_record_required")
                raw=sys.stdin.buffer.read(MAX_MESSAGE+1)
                out=store.send(args.conversation,raw.decode("utf-8"),expected_revision=args.revision,allow_record=True)
            elif op=="review":out=store.review(args.conversation,args.turn,expected_revision=args.revision)
            elif op=="run":out=store.run(args.conversation,args.turn,expected_revision=args.revision,
                                           reviewed_digest=args.review_digest,allow_run=args.allow_run)
            else:out=store.cancel(args.conversation,args.turn,expected_revision=args.revision,allow_cancel=args.allow_cancel)
        print(json.dumps(out,ensure_ascii=False,indent=2));return 0
    except ChatError as exc:
        print("Local chat refused: "+str(exc),file=sys.stderr);return 2
    except (OSError,sqlite3.Error,ValueError):
        print("Local chat store unavailable or invalid",file=sys.stderr);return 2


if __name__=="__main__":
    raise SystemExit(main())
