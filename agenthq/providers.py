"""Local provider adapter contract. Metadata only; no auth requests or installations."""
import json
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import re
import shutil
import selectors
import subprocess
import tempfile
import time
from pathlib import Path

from . import owned_lifecycle

MARKER = "providers/1"
NAMES = {"codex": "Codex", "opencode": "OpenCode", "claude-code": "Claude Code",
         "copilot": "GitHub Copilot CLI", "acp": "Agent Client Protocol"}
COMMANDS = {"codex": "codex", "opencode": "opencode", "claude-code": "claude", "copilot": "copilot"}
ROLES = ("implementer", "reviewer", "tester", "researcher")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
_IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")
_SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
MAX_LINE = 128 * 1024
MAX_EVENTS = 1_000_000
# Terminal-event counts are observations, not prices or authentication.  Reject
# booleans, negative values, oversized numbers and inconsistent subsets.
USAGE_FIELDS=("input_tokens","output_tokens","cached_input_tokens","reasoning_output_tokens")
MAX_USAGE=10**12

MAX_RUNTIME_STDOUT=16*1024*1024
_RUNTIME_ENV=frozenset(("PATH","HOME","USER","LOGNAME","LANG","TERM",
                       "TMPDIR","TMP","TEMP","CODEX_HOME","XDG_CONFIG_HOME",
                       "XDG_CACHE_HOME","XDG_DATA_HOME","SSL_CERT_FILE","SSL_CERT_DIR",
                       "LC_ALL","LC_CTYPE","LC_COLLATE","LC_MESSAGES","LC_MONETARY",
                       "LC_NUMERIC","LC_TIME","LC_ADDRESS","LC_IDENTIFICATION",
                       "LC_MEASUREMENT","LC_NAME","LC_PAPER","LC_TELEPHONE"))


@dataclass(frozen=True)
class RuntimeContract:
    """One explicitly authorized native launch, not an account or model receipt.

    Construction is local trusted runner code only. Request/profile fields never
    select credentials, an executable, ambient env, or additional argv.
    """
    provider: str
    transport: str
    credential_source: str
    timeout_seconds: float
    max_stdout_bytes: int

    def __post_init__(self):
        if (self.provider!="codex" or self.transport not in
                ("trusted_local_cli","synthetic_cooperative") or
                self.credential_source!=("none" if self.transport=="synthetic_cooperative"
                                         else "cli_managed_session_only") or
                type(self.timeout_seconds) not in (int,float) or
                not 0<self.timeout_seconds<=86400 or not math.isfinite(self.timeout_seconds) or
                type(self.max_stdout_bytes) is not int or
                not 1<=self.max_stdout_bytes<=MAX_RUNTIME_STDOUT):
            raise ValueError("Invalid local provider runtime contract")

    def public(self):
        # Even a successful CLI/fixture process is not verified account access,
        # billing, permission to use another provider, or independent task proof.
        return {"provider":self.provider,"transport":self.transport,
                "authorization":"explicit_local_execution",
                "credential_source":self.credential_source,
                "provider_authorization":"not_applicable" if self.credential_source=="none" else "unverified",
                "model_access":"unverified","billing":"unverified",
                "ambient_api_keys":False,"ambient_proxy_credentials":False,
                "timeout_seconds":self.timeout_seconds,"max_stdout_bytes":self.max_stdout_bytes}


def runtime_contract(profile, *, allow_execute=False, timeout_seconds,
                     max_stdout_bytes=None, synthetic_cooperative=False):
    if allow_execute is not True:
        raise PermissionError("Explicit local provider execution authorization is required")
    if type(synthetic_cooperative) is not bool:
        raise ValueError("Invalid synthetic lifecycle selection")
    p=validate_profile(profile)
    adapter_for(p)  # unavailable provider never falls back to another account
    if synthetic_cooperative and (p["model"] or p["effort"]):
        raise ValueError("Synthetic cooperative fixture cannot request a model")
    return RuntimeContract(p["provider"],
        "synthetic_cooperative" if synthetic_cooperative else "trusted_local_cli",
        "none" if synthetic_cooperative else "cli_managed_session_only",
        timeout_seconds, MAX_RUNTIME_STDOUT if max_stdout_bytes is None else max_stdout_bytes)


@contextmanager
def runtime_environment(contract, source=None):
    """Pass only approved process configuration, not ambient provider/API keys.

    Native execution deliberately uses the selected trusted CLI's own local
    sign-in/config. HQ never reads the sign-in file, resolves a secret from the
    registry, forwards raw API tokens/proxy credentials, or logs the env.
    The cooperative fixture has a brand-new scratch home instead.
    """
    if type(contract) is not RuntimeContract:
        raise ValueError("Exact local runtime contract required")
    source=os.environ if source is None else source
    env={k:v for k,v in source.items() if isinstance(k,str) and isinstance(v,str) and
         k in _RUNTIME_ENV}
    env["GIT_TERMINAL_PROMPT"]="0"
    if contract.credential_source=="none":
        with tempfile.TemporaryDirectory(prefix="hq-runtime-fixture-") as home:
            # Drop even path-only account selection/config and certificate
            # overrides before exposing the fixture's single owned process.
            scratch={k:v for k,v in env.items() if k in ("PATH","LANG","LC_ALL")}
            scratch.update(HOME=home,CODEX_HOME=home,XDG_CONFIG_HOME=home,
                           XDG_CACHE_HOME=home,XDG_DATA_HOME=home,TMPDIR=home,
                           GIT_TERMINAL_PROMPT="0")
            yield scratch
    else:
        yield env



def _unique_usage_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("ambiguous native usage object")
        result[key]=value
    return result


def native_usage(value):
    if not isinstance(value,dict):
        return None
    observed={k:value.get(k) for k in USAGE_FIELDS}
    if not any(observed[k] is not None for k in ("input_tokens","output_tokens")):
        return None
    if any(v is not None and (type(v) is not int or not 0<=v<=MAX_USAGE) for v in observed.values()):
        return None
    for part,total in (("cached_input_tokens","input_tokens"),("reasoning_output_tokens","output_tokens")):
        if observed[part] is not None and (observed[total] is None or observed[part]>observed[total]):
            return None
    return observed


def validate_profile(value=None):
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - {"provider", "model", "effort", "role", "options"}:
        raise ValueError("Invalid provider profile")
    provider=value.get("provider","codex")
    model=value.get("model","")
    effort=value.get("effort","")
    role=value.get("role","implementer")
    options=value.get("options",{})
    if not isinstance(provider,str) or provider not in NAMES or role not in ROLES:
        raise ValueError("Unknown provider or task role")
    if not isinstance(model,str) or (model and not _IDENT.fullmatch(model)):
        raise ValueError("Invalid model identifier")
    if not isinstance(effort,str) or (effort and effort not in EFFORTS):
        raise ValueError("Unrecognized reasoning effort")
    if not isinstance(options,dict) or options:
        raise ValueError("No free-form provider or execution options are supported")
    if provider != "codex" and (model or effort):
        raise ValueError("Model/reasoning overrides are not enabled for this adapter")
    return dict(provider=provider, model=model, effort=effort, role=role, options={})


def encode_profile(value=None):
    return json.dumps(validate_profile(value), sort_keys=True, separators=(",",":"))


def migrate(conn):
    if conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not conn.execute("SELECT 1 FROM meta WHERE key=?", (MARKER,)).fetchone():
            conn.execute("""CREATE TABLE mission_provider_profiles (
                         task_id INTEGER PRIMARY KEY REFERENCES mission_tasks(id) ON DELETE CASCADE,
                         profile_json TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE mission_provider_runs (
                         attempt_id INTEGER PRIMARY KEY REFERENCES mission_attempts(id) ON DELETE CASCADE,
                         profile_json TEXT NOT NULL, session_id TEXT NOT NULL DEFAULT '',
                         outcome TEXT NOT NULL, events INTEGER NOT NULL,
                         observed_terminal INTEGER NOT NULL DEFAULT 0)""")
            conn.execute("INSERT INTO meta(key,value) VALUES(?, '1')",(MARKER,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def store_profile(conn, task_id, value=None):
    """Call inside mission creation transaction. A task's profile is immutable."""
    profile=validate_profile(value)
    conn.execute("INSERT INTO mission_provider_profiles(task_id,profile_json) VALUES(?,?)",
                 (task_id, encode_profile(profile)))
    return profile


def read_profile(conn, task_id):
    row=conn.execute("SELECT profile_json FROM mission_provider_profiles WHERE task_id=?", (task_id,)).fetchone()
    return validate_profile(json.loads(row[0]) if row else None)


def public_profile(value):
    p=validate_profile(value)
    return {k:p[k] for k in ("provider","model","effort","role")}


def availability():
    """Only PATH presence is observed, not auth, provider permissions or model availability."""
    rows=[]
    for provider,name in NAMES.items():
        cmd=COMMANDS.get(provider)
        present=bool(cmd and shutil.which(cmd))
        rows.append({"provider":provider,"name":name,"present":present if cmd else None,
                     "execution":"native" if provider=="codex" else "not_enabled",
                     "authorization":"unverified", "model_access":"unverified",
                     "capability_basis":"adapter contract; runtime flags and account access are separate",
                     "capabilities":{"start":provider=="codex","checkpoint_resume":provider=="codex",
                                     "native_resume":False,"cancel_owned_process":provider=="codex",
                                     "normalized_events":provider=="codex","model_override":provider=="codex",
                                     "effort_override":provider=="codex","local_role":True,
                                     "provider_options":False},
                     "note":"Local CLI path and help are not evidence of account access." if provider=="codex" else
                     ("ACP v1 protocol contract; no native launch enabled." if provider=="acp" else
                      "Independent CLI detection only; native launch has not been validated.")})
    return rows


_PROBE_TIMEOUT = 7
_PROBE_LIMIT = 256 * 1024


class _ProbeIncomplete(ValueError):
    """A fixed, non-provider-controlled reason. Partial output is never evidence."""


def _probe_capture(exe, args, home):
    # Explicit trusted local executable only, with a scratch config home and no auth/proxy variables.
    env={"PATH":os.environ.get("PATH") or os.defpath,"HOME":home,"CODEX_HOME":home,"XDG_CONFIG_HOME":home,
         "XDG_CACHE_HOME":home,"XDG_DATA_HOME":home,"CLAUDE_CONFIG_DIR":home,
         "COPILOT_HOME":home,"LANG":"C","NO_COLOR":"1"}
    owned_lifecycle.child_preflight()
    p=subprocess.Popen([exe,*args], cwd=home, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline=time.monotonic()+_PROBE_TIMEOUT
    data=bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(p.stdout,selectors.EVENT_READ)
            while True:
                left=deadline-time.monotonic()
                if left<=0 or not selector.select(left):
                    raise _ProbeIncomplete("metadata_output_timeout")
                chunk=os.read(p.stdout.fileno(),min(8192,_PROBE_LIMIT-len(data)+1))
                if not chunk:
                    break  # real pipe EOF; a leader exit or a momentary empty pipe is not EOF
                data.extend(chunk)
                if len(data)>_PROBE_LIMIT:
                    raise _ProbeIncomplete("metadata_output_limit")
        left=deadline-time.monotonic()
        if left<=0:
            raise _ProbeIncomplete("metadata_output_timeout")
        code=owned_lifecycle.wait_exit(p,left)
    except owned_lifecycle.LifecycleError:
        # Identity is uncertain. Never signal or adopt another PID as a fallback.
        raise _ProbeIncomplete("metadata_cleanup_unconfirmed") from None
    except BaseException as exc:
        try:
            owned_lifecycle.stop_group(p)
        except (OSError,ValueError,subprocess.SubprocessError):
            raise _ProbeIncomplete("metadata_cleanup_unconfirmed") from None
        if isinstance(exc,subprocess.TimeoutExpired):
            raise _ProbeIncomplete("metadata_exit_timeout") from None
        raise
    else:
        try:
            owned_lifecycle.reap_exit(p,code,max(0,deadline-time.monotonic()))
        except (OSError,ValueError,subprocess.SubprocessError):
            raise _ProbeIncomplete("metadata_cleanup_unconfirmed") from None
    finally:
        p.stdout.close()
    if code!=0:
        raise _ProbeIncomplete("metadata_nonzero_exit")
    return data.decode("utf-8","replace")


def probe(provider, binary=None):
    if provider not in COMMANDS:
        raise ValueError("Select one known CLI runtime; ACP must negotiate with an explicit implementation")
    exe=shutil.which(binary or COMMANDS[provider])
    if not exe:
        return {"provider":provider,"status":"missing","auth":"unverified","flags":{}}
    exe=os.path.realpath(exe)
    with tempfile.TemporaryDirectory(prefix="hq-provider-probe-") as home:
        try:
            version=_probe_capture(exe,["--version"],home)
            helptext=_probe_capture(exe,["exec","--help"] if provider=="codex" else
                                   ["run","--help"] if provider=="opencode" else ["--help"],home)
        except _ProbeIncomplete as exc:
            return {"provider":provider,"status":"probe_incomplete","reason":str(exc),"auth":"unverified","flags":{}}
        except (OSError,ValueError,subprocess.SubprocessError):
            return {"provider":provider,"status":"probe_failed","auth":"unverified","flags":{}}
    match=re.search(r"(?<![A-Za-z0-9])\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]{1,48})?",version[:1000])
    if not match or not helptext.strip():
        return {"provider":provider,"status":"probe_incomplete","reason":"metadata_missing",
                "version":match.group(0) if match else None,"flags":{},"auth":"unverified",
                "model_access":"unverified","native_launch_validated":False}
    flags={name:bool(re.search(rf"(?<![\w-])--{name}(?![\w-])",helptext)) for name in
           ("json","ephemeral","sandbox","model","effort","config","output-format","print","resume","acp")}
    return {"provider":provider,"status":"metadata_observed",
            "version":match.group(0),"flags":flags,"auth":"unverified",
            "model_access":"unverified","native_launch_validated":False}


def _classify(error):
    # Codex exec JSONL commonly supplies prose, not stable typed codes. Keep only a fixed
    # diagnostic class. Never persist or display provider-controlled error strings.
    if not isinstance(error,dict):return "provider_error"
    code=error.get("code")
    status=error.get("status")
    if status==401 or status==403 or code in ("unauthorized","auth_required","authentication_error"):
        return "provider_auth_reported"
    if status==429 or code in ("rate_limit_exceeded","insufficient_quota","quota_exceeded"):
        return "provider_limit_reported"
    message=error.get("message","")
    if isinstance(message,str):
        s=message[:8192].lower()
        if re.search(r"\b(?:401 unauthorized|authentication (?:failed|required)|not logged in|please (?:log|sign) in|invalid api key|unauthorized)\b",s):
            return "provider_auth_suspected"
        if re.search(r"\b(?:429 too many requests|rate limit(?:ed| exceeded)?|insufficient quota|quota exceeded|usage limit|usage credits)\b",s):
            return "provider_limit_suspected"
        if re.search(r"\b(?:model not found|unsupported model|model is not available|model unavailable)\b",s):
            return "provider_model_suspected"
    return "provider_error"


class CodexEvents:
    """Bounded stream decoder. Text, tool commands, raw errors and payloads stay ephemeral."""
    def __init__(self):
        self.buffer=b"";self.drop=False;self.count=0;self.session_id="";self.outcome="unobserved"
        self.completed=False;self.failed=False
        self.completed_events=0;self.usage_report=None;self.usage_uncertain=False
    def _line(self,line):
        if self.count>=MAX_EVENTS:
            self.usage_uncertain=True
            return
        if not line:return
        try:value=json.loads(line)
        except (ValueError,UnicodeDecodeError,RecursionError):return
        if not isinstance(value,dict):return
        kind=value.get("type")
        if kind=="thread.started":
            sid=value.get("thread_id")
            if isinstance(sid,str) and _UUID.fullmatch(sid) and not self.session_id:self.session_id=sid
        elif kind=="turn.completed":
            self.completed=True
            self.completed_events+=1
            # One ephemeral exec turn is expected. Do not sum ambiguous or
            # repeated terminal reports (which may be cumulative/duplicates).
            if self.completed_events==1:
                try:
                    strict=json.loads(line,object_pairs_hook=_unique_usage_pairs)
                    self.usage_report=native_usage(strict.get("usage"))
                except (ValueError,UnicodeDecodeError,RecursionError):
                    self.usage_report=None
            else:
                self.usage_report=None
        elif kind in ("error","turn.failed"):
            if kind=="turn.failed":self.failed=True
            self.outcome=_classify(value.get("error",value))
        elif kind not in ("turn.started","item.started","item.updated","item.completed"):
            return
        self.count+=1
    def feed(self,data):
        parts=data.split(b"\n")
        for i,part in enumerate(parts):
            ended=i<len(parts)-1
            if not self.drop and len(self.buffer)+len(part)<=MAX_LINE:self.buffer+=part
            else:self.buffer=b"";self.drop=True;self.usage_uncertain=True
            if ended:
                if not self.drop:self._line(self.buffer)
                self.buffer=b"";self.drop=False
    def result(self, rc=None, interrupted=False):
        if interrupted:outcome="interrupted"
        elif self.outcome!="unobserved" and (self.failed or not self.completed):outcome=self.outcome
        elif rc==0:outcome="completed" if self.completed else "exit_only"
        else:outcome="process_failed"
        return {"session_id":self.session_id,"events":self.count,"outcome":outcome,
                "observed_terminal":self.completed or self.outcome!="unobserved",
                "native_usage":self.usage_report if (not self.failed and self.completed_events==1 and
                    not self.usage_uncertain and not self.buffer and not self.drop) else None}


class CodexAdapter:
    provider="codex"
    def capabilities(self):
        return availability()[0]["capabilities"]
    def start(self, exe, profile, observed=None):
        p=validate_profile(profile)
        if p["provider"]!=self.provider:raise ValueError("Wrong provider adapter")
        argv=[exe,"exec","--sandbox","workspace-write","--ephemeral","--json"]
        if p["model"]:
            if not observed or not observed["flags"].get("model"):raise ValueError("Model override not confirmed by CLI help")
            argv.extend(["--model",p["model"]])
        if p["effort"]:
            if not observed or not observed["flags"].get("effort"):raise ValueError("Reasoning override not confirmed by CLI help")
            argv.extend(["--effort",p["effort"]])
        return argv+["-"]
    def resume(self,exe,profile,checkpoint_sha,observed=None):
        if not isinstance(checkpoint_sha,str) or not _SHA.fullmatch(checkpoint_sha):
            raise ValueError("Resume requires an immutable Git checkpoint")
        # A retry starts a fresh ephemeral session on its own fenced worktree, never a native chat replay.
        return self.start(exe,profile,observed)
    def runtime_contract(self, profile, **limits):
        return runtime_contract(profile,**limits)
    def cancel(self, process, stop_owned_group):
        stop_owned_group(process)
    def events(self):
        return CodexEvents()


def adapter_for(profile):
    p=validate_profile(profile)
    if p["provider"]!="codex":
        raise ValueError(NAMES[p["provider"]]+" native execution is not validated; no fallback to another account")
    return CodexAdapter()


def record_run(conn, job, profile, result):
    from agenthq import mission
    with mission._write(conn):
        a=mission._leased(conn,job["id"],job["lease_token"])
        if not a or a["id"]!=job["attempt_id"]:
            raise ValueError("Provider observation belongs to an expired or different attempt")
        conn.execute("""INSERT INTO mission_provider_runs(attempt_id,profile_json,session_id,
                         outcome,events,observed_terminal) VALUES(?,?,?,?,?,?)""",
                     (a["id"],encode_profile(profile),result["session_id"],result["outcome"],
                      result["events"],int(result["observed_terminal"])))
        counts=native_usage(result.get("native_usage"))
        if counts is not None and validate_profile(profile)["provider"]=="codex" and result["observed_terminal"] is True:
            # Additive, lazily created metadata table. A historic DB without an
            # observation stays unknown; no migration overwrites old runs.
            conn.execute("""CREATE TABLE IF NOT EXISTS mission_provider_usage(
                attempt_id INTEGER PRIMARY KEY REFERENCES mission_provider_runs(attempt_id) ON DELETE CASCADE,
                input_tokens INTEGER,output_tokens INTEGER,cached_input_tokens INTEGER,
                reasoning_output_tokens INTEGER,recorded_at INTEGER NOT NULL)""")
            conn.execute("INSERT INTO mission_provider_usage VALUES(?,?,?,?,?,?)",
                         (a["id"],*(counts[k] for k in USAGE_FIELDS),int(time.time())))


def run_public(conn, attempt_id):
    row=conn.execute("SELECT profile_json,session_id,outcome,events,observed_terminal FROM mission_provider_runs WHERE attempt_id=?", (attempt_id,)).fetchone()
    if not row:return None
    return {"profile":public_profile(json.loads(row[0])),"session_observed":bool(row[1]),
            "outcome":row[2],"events":row[3],"terminal_observed":bool(row[4])}


def configure(sub):
    cli=sub.add_parser("providers",help="local provider capabilities; no account or model calls")
    ops=cli.add_subparsers(dest="provider_action",required=True)
    ops.add_parser("list").set_defaults(fn=dispatch)
    p=ops.add_parser("probe",help="explicit version/help-only probe of a trusted installed CLI")
    p.add_argument("provider",choices=list(COMMANDS))
    p.add_argument("--binary",help="explicit trusted executable (optional)")
    p.set_defaults(fn=dispatch)


def dispatch(_conn,args):
    if args.provider_action=="list":
        print(json.dumps(availability(),indent=2));return
    print(json.dumps(probe(args.provider,args.binary),indent=2))
