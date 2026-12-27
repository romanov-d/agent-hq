"""Owner-operated offline application of a reviewed visual graph proposal."""
from contextlib import closing
from pathlib import Path
import hmac
import json
import os
import stat
import sys

from agenthq import artifact_workbench as workbench, core


def configure(sub):
    command = sub.add_parser("artifact-edit", help="review a Mermaid proposal on stdin, optionally apply the exact reviewed digest")
    command.add_argument("--db", required=True)
    command.add_argument("--project-id", required=True, type=int)
    command.add_argument("--approve-digest", help="explicit approval of the whole exact diff; omit for read-only review")
    command.set_defaults(workspace_offline=dispatch)


def dispatch(args):
    # This command is intentionally not exposed through HTTP, MCP or a runner.
    db = Path(args.db).expanduser()
    if not db.is_absolute() or db.resolve(strict=True) != db:
        raise ValueError("Select the absolute existing workspace DB")
    st = db.lstat()
    if not (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1):
        raise ValueError("Select one owner-controlled workspace DB")
    raw = sys.stdin.buffer.read(workbench.TEXT_LIMIT + 1)
    proposal = workbench._json(workbench._text(raw))
    if (type(proposal) is not dict or set(proposal) != {"schema","project_id","commit","path","graph","reviewed_digest"}
            or proposal["schema"] != "agenthq.mermaid-proposal/v1"
            or type(proposal["project_id"]) is not int or proposal["project_id"] != args.project_id
            or type(proposal["reviewed_digest"]) is not str or not workbench._HEX.fullmatch(proposal["reviewed_digest"])):
        raise ValueError("Invalid proposal or project selector")
    with closing(core.connect(str(db))) as conn:
        row = conn.execute("SELECT scope_token FROM projects WHERE id=?", (args.project_id,)).fetchone()
        if row is None:
            raise ValueError("Registered project unavailable")
        result = workbench.review_mermaid_graph(conn,args.project_id,row["scope_token"],proposal["commit"],proposal["path"],proposal["graph"])
        digest = result["review"]["review_digest"]
        if not hmac.compare_digest(digest,proposal["reviewed_digest"]):
            raise ValueError("Artifact changed; prepare a fresh proposal")
        if args.approve_digest is None:
            output = result["review"]
        else:
            if not workbench._HEX.fullmatch(args.approve_digest) or not hmac.compare_digest(digest,args.approve_digest):
                raise ValueError("Approve exactly the reviewed diff digest")
            output = workbench.apply_edit(conn,args.project_id,row["scope_token"],proposal["commit"],proposal["path"],
                       workbench.mermaid_source(proposal["graph"]),reviewed_digest=digest,allow_owner=True)
    # ASCII JSON keeps terminal control/bidi text inert.
    print(json.dumps(output,ensure_ascii=True,indent=2))
    return 0
