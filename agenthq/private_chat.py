"""Opt-in owner TLS bridge for an explicitly pre-initialized project chat store.

No provider execution, network, automatic imports, filesystem path from a request,
or implicit initialization. All chat data remains outside the workspace snapshot.
"""
from pathlib import Path
import hmac
from types import MappingProxyType
from . import local_chat
from .private_access import AccessError, Forbidden, MissingProject, SCOPE, _id, _project_scope, private_file

MAX_CHATS = 32
PROVIDER_LABELS = tuple(sorted(local_chat.PROVIDERS-{"fixture"}))


class Conflict(AccessError):
    """Fixed stale/pending-state refusal; no private data in response."""


class ChatBindings:
    def __init__(self, stores):
        if not isinstance(stores, dict) or not 1 <= len(stores) <= MAX_CHATS:
            raise ValueError("Explicit scoped chat stores required")
        checked = {}
        identities = {}
        for pid, candidate in stores.items():
            _id(pid)
            # Startup selection is owner-side only; refuse shared/unsafe paths.
            path, info = private_file(candidate)
            if path in checked.values():
                raise ValueError("A chat store may bind only one selected project")
            checked[pid] = path
            identities[pid] = (info.st_dev,info.st_ino)
        self.stores = MappingProxyType(checked)
        self.identities = MappingProxyType(identities)

    def ids(self, authorized_projects):
        return [p["project_id"] for p in authorized_projects if p["project_id"] in self.stores]

    def _store(self, workspace, pid):
        path = self.stores.get(pid)
        if path is None:
            raise MissingProject("Chat unavailable")
        current, info = private_file(path)
        if current != path or (info.st_dev,info.st_ino) != self.identities[pid]:
            raise MissingProject("Chat store changed")
        # Validate even SQLite companions before opening any conversation body.
        for suffix in ("-wal", "-shm", "-journal"):
            companion = Path(str(path)+suffix)
            if companion.exists() or companion.is_symlink():
                private_file(companion)
        row = workspace.execute("SELECT path FROM projects WHERE id=?", (pid,)).fetchone()
        if not row or not row[0]:
            raise MissingProject("Chat unavailable")
        db = next(row[2] for row in workspace.execute("PRAGMA database_list") if row[1]=="main")
        if not db:
            raise MissingProject("Chat unavailable")
        return local_chat.Store(Path(db), path, Path(row[0]))

    def dispatch(self, access, session, csrf, data):
        if type(data) is not dict:
            raise ValueError("Chat action required")
        op = data.get("action")
        pid = _id(data.get("project_id"))
        fields = {"action","project_id"}
        options = {
            "scope": set(),
            "list": set(),
            "new": {"provider","title","allow_record"},
            "show": {"conversation_id","include_messages"},
            "send": {"conversation_id","message","expected_revision","allow_record"},
            "cancel": {"conversation_id","turn_id","expected_revision","allow_cancel"},
        }
        if type(op) is not str or op not in options:
            raise ValueError("Unsupported chat action")
        if op != "scope":
            fields.add("project_token")
        if set(data) != fields|options[op]:
            raise ValueError("Unexpected chat fields")

        with access.authorized(session,project_id=pid,csrf=csrf) as (_, workspace):
            token = _project_scope(workspace,pid)
            if not token or (op!="scope" and (type(data["project_token"]) is not str or not SCOPE.fullmatch(data["project_token"]) or not hmac.compare_digest(data["project_token"],token))):
                raise MissingProject("Chat unavailable")
            try:
                store = self._store(workspace,pid)
                if op in ("scope","list"):
                    result = {"conversations":store.list(),
                              "providers":[local_chat.adapter_status(p) for p in PROVIDER_LABELS]}
                elif op=="new":
                    # The diagnostic checksum adapter remains CLI-only.
                    if data["provider"] not in PROVIDER_LABELS:
                        raise ValueError("Unsupported provider")
                    result = store.new(data["provider"],title=data["title"],allow_record=data["allow_record"])
                elif op=="show":
                    if data["include_messages"] is not True:
                        raise Forbidden("Explicit message read required")
                    result = store.show(data["conversation_id"],include_messages=True)
                elif op=="send":
                    result = store.send(data["conversation_id"],data["message"],expected_revision=data["expected_revision"],
                                        allow_record=data["allow_record"])
                else:
                    result = store.cancel(data["conversation_id"],data["turn_id"],expected_revision=data["expected_revision"],
                                          allow_cancel=data["allow_cancel"])
            except local_chat.ChatError as exc:
                reason=str(exc)
                if reason in ("conversation_revision_changed","existing_pending_turn","pending_turn_required"):
                    raise Conflict("Conversation changed") from None
                if reason in ("conversation_not_found","turn_not_found_or_invalid","chat_scope_changed",
                              "current_registered_project_unavailable","chat_scope_or_store_changed"):
                    raise MissingProject("Chat unavailable") from None
                if reason.startswith("explicit_"):
                    raise Forbidden("Explicit action required") from None
                if reason in ("invalid_or_credential_like_message","invalid_revision","invalid_conversation_or_turn",
                              "conversation_limit","turn_limit","unknown_provider"):
                    raise ValueError("Malformed chat action") from None
                raise AccessError("Chat unavailable") from None
            return {"project_id":pid,"project_token":token,"result":result,
                    "live_model_execution_enabled":False,"network_execution_enabled":False}
