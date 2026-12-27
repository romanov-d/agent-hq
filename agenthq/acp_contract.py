"""Small ACP v1 stdio contract. No automatic authorizations or host callbacks.

This is the protocol layer, not a validated provider runtime. A transport owner
must spawn an authorized installed agent and enforce its process/worktree limits.
"""
import json
import re
from pathlib import Path

_SESSION=re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z")


class ACPConversation:
    def __init__(self):
        self.counter=0
        self.pending={}
        self.session_id=None
        self.initialized=False
        self.load_session=False
        self.events=0
        self.finished=False
    def _request(self, method, params):
        self.counter+=1
        self.pending[self.counter]=method
        return {"jsonrpc":"2.0","id":self.counter,"method":method,"params":params}
    def initialize(self):
        if self.initialized or self.pending:raise ValueError("ACP initialization already requested")
        return self._request("initialize",{"protocolVersion":1,"clientCapabilities":{"fs":{
            "readTextFile":False,"writeTextFile":False},"terminal":False},"clientInfo":{"name":"agent-hq","version":"1"}})
    def start(self, root):
        if not self.initialized or self.session_id:raise ValueError("ACP session must follow initialization")
        if not Path(root).is_absolute():raise ValueError("ACP needs an explicit absolute repository path")
        return self._request("session/new",{"cwd":str(Path(root).resolve()),"mcpServers":[]})
    def resume(self, root, checkpoint):
        # HQ retries retain Git checkpoint semantics; native session replay could cross worktrees.
        if not isinstance(checkpoint,str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}",checkpoint):
            raise ValueError("ACP resume requires a Git checkpoint")
        return self.start(root)
    def prompt(self, text):
        if not self.session_id or self.finished or "session/prompt" in self.pending.values():
            raise ValueError("ACP prompt requires one active idle session")
        if not isinstance(text,str) or len(text.encode("utf-8"))>256*1024:
            raise ValueError("ACP prompt too large")
        return self._request("session/prompt",{"sessionId":self.session_id,"prompt":[{"type":"text","text":text}]})
    def cancel(self):
        if not self.session_id:raise ValueError("No ACP session to cancel")
        return {"jsonrpc":"2.0","method":"session/cancel","params":{"sessionId":self.session_id}}
    def accept(self, message):
        """Return response for an agent-initiated request, or None. Never return file contents."""
        if not isinstance(message,dict) or message.get("jsonrpc")!="2.0":raise ValueError("Invalid ACP envelope")
        method=message.get("method")
        if isinstance(method,str):
            if "id" in message:
                # A session permission request never receives blanket approval. The
                # cancellation outcome is defined by ACP v1; other host methods denied.
                rid=message["id"]
                if type(rid) not in (str,int) or isinstance(rid,str) and len(rid)>256:
                    raise ValueError("Invalid ACP callback ID")
                result={"jsonrpc":"2.0","id":rid}
                if method=="session/request_permission":
                    result["result"]={"outcome":{"outcome":"cancelled"}}
                else:result["error"]={"code":-32601,"message":"Client method disabled"}
                return result
            if method=="session/update":
                params=message.get("params")
                if isinstance(params,dict) and self.session_id and params.get("sessionId")==self.session_id:
                    self.events+=1
            return None
        rid=message.get("id")
        if type(rid) is not int or rid not in self.pending:raise ValueError("Unmatched ACP response")
        method=self.pending.pop(rid)
        if "error" in message:raise ValueError("Agent returned an ACP error; inspect privately")
        result=message.get("result")
        if not isinstance(result,dict):raise ValueError("ACP result missing")
        if method=="initialize":
            if type(result.get("protocolVersion")) is not int or result.get("protocolVersion")!=1:raise ValueError("Unsupported ACP protocol version")
            self.initialized=True
            caps=result.get("agentCapabilities") or {}
            self.load_session=isinstance(caps,dict) and caps.get("loadSession") is True
        elif method=="session/new":
            session=result.get("sessionId")
            if not isinstance(session,str) or not _SESSION.fullmatch(session):raise ValueError("Invalid native ACP session ID")
            self.session_id=session
        elif method=="session/prompt":
            reason=result.get("stopReason")
            if reason not in ("end_turn","max_tokens","max_turn_requests","refusal","cancelled"):
                raise ValueError("Unknown ACP stop reason")
            self.finished=True
        return None


def ndjson(message):
    return json.dumps(message,separators=(",",":"),ensure_ascii=False).encode("utf-8")+b"\n"
