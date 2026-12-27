"""Rootless local OCI sandbox foundation; fixed, synthetic probe only.

No CLI/server dispatch hook, installation, image pull, arbitrary tool, network
allowlist or MCP execution. Validation and observed metadata are not proof of
runtime enforcement. Run only on an explicitly authorized existing daemon.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import stat
import tempfile
import uuid

from . import proof, review_git, workspace_snapshot

SCHEMA = "agenthq.container-probe/v1"
HEX = re.compile(r"[a-f0-9]{64}\Z")
SCOPE = re.compile(r"[a-f0-9]{32}\Z")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}\Z")
IMAGE_REF = re.compile(r"(?:[a-z0-9]+(?:[._-][a-z0-9]+)*/)*[a-z0-9]+(?:[._-][a-z0-9]+)*@sha256:[a-f0-9]{64}\Z")
SAFE_MOUNT = re.compile(r"/[a-zA-Z0-9._/-]+\Z")
NAME = re.compile(r"agenthq-synthetic-[a-f0-9]{32}\Z")
LABEL = "com.agenthq.synthetic-probe"
CLI_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
FIXTURE_NAME = "fixture.txt"
FIXTURE_BYTES = b"Agent HQ synthetic isolation fixture\n"
FIXTURE_SHA256 = hashlib.sha256(FIXTURE_BYTES).hexdigest()
LIMIT_KEYS = {"cpu_millis", "memory_bytes", "pids", "timeout_seconds"}
SPEC_KEYS = {"schema", "purpose", "backend", "image_ref", "snapshot_digest", "scope_token", "commit_sha", "limits", "network", "workspace_access"}
DOCKER_INFO_FORMAT = ('{"os":{{json .OSType}},"version":{{json .ServerVersion}},"cgroup_version":{{json .CgroupVersion}},'
                      '"cgroup_driver":{{json .CgroupDriver}},"security":{{json .SecurityOptions}},'
                      '"memory":{{json .MemoryLimit}},"swap":{{json .SwapLimit}},"cpu_period":{{json .CpuCfsPeriod}},'
                      '"cpu_quota":{{json .CpuCfsQuota}},"pids":{{json .PidsLimit}}}')
PODMAN_INFO_FORMAT = ('{"os":{{json .Host.OS}},"version":{{json .Version.Version}},"cgroup_version":{{json .Host.CgroupVersion}},'
                      '"cgroup_driver":{{json .Host.CgroupManager}},"controllers":{{json .Host.CgroupControllers}},'
                      '"rootless":{{json .Host.Security.Rootless}},"seccomp":{{json .Host.Security.SeccompEnabled}}}')
IMAGE_FORMAT = ('{"id":{{json .Id}},"digests":{{json .RepoDigests}},"os":{{json .Os}},'
                '"architecture":{{json .Architecture}},"volumes":{{json .Config.Volumes}}}')
CONTAINER_FORMAT = ('{"id":{{json .Id}},"name":{{json .Name}},"image":{{json .Image}},"labels":{{json .Config.Labels}},'
                    '"user":{{json .Config.User}},"entrypoint":{{json .Config.Entrypoint}},"cmd":{{json .Config.Cmd}},'
                    '"workdir":{{json .Config.WorkingDir}},"healthcheck":{{json .Config.Healthcheck}},"host":{{json .HostConfig}},"mounts":{{json .Mounts}},'
                    '"running":{{json .State.Running}},"status":{{json .State.Status}}}')
OWNERSHIP_FORMAT = '{"id":{{json .Id}},"name":{{json .Name}},"marker":{{json (index .Config.Labels "' + LABEL + '")}}}'
PROBE_KEYS = {"fixture_read", "workspace_write_denied", "workspace_mount_readonly", "root_mount_readonly", "outside_read_denied",
              "host_socket_absent", "nonroot", "caps_zero", "no_new_privileges", "seccomp_filter", "loopback_only",
              "no_route", "host_loopback_denied", "memory_limit", "swap_limit", "pids_limit", "cpu_limit"}
# Fixed stdlib probe. No interpreted source from the snapshot, no arbitrary
# subprocess, no DNS or public address. Only synthetic file and loopback.
PROBE_CODE = r'''
import hashlib,json,os,socket,sys
port=int(sys.argv[1]); outside=sys.argv[2]; mem=int(sys.argv[3]); pids=int(sys.argv[4]); cpu=int(sys.argv[5]); fixture=sys.argv[6]
def text(p):
    with open(p,'r',encoding='utf-8') as f: return f.read(65536)
def denied_read(p):
    try:
        with open(p,'rb') as f: f.read(1)
    except OSError: return True
    return False
def denied_write(p):
    try:
        with open(p,'xb') as f: f.write(b'probe')
    except OSError: return True
    return False
def readonly(p):
    for row in text('/proc/self/mountinfo').splitlines():
        fields=row.split(' ')
        if len(fields)>6 and fields[4]==p:
            return 'ro' in fields[5].split(',')
    return False
def denied_loopback():
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
            s.settimeout(.5); s.connect(('127.0.0.1',port))
    except OSError: return True
    return False
with open('/workspace/fixture.txt','rb') as f: fixture_ok=hashlib.sha256(f.read(4096)).hexdigest()==fixture
status=dict((a,b.strip()) for a,b in (line.split(':',1) for line in text('/proc/self/status').splitlines() if ':' in line))
quota,period=text('/sys/fs/cgroup/cpu.max').strip().split()
routes=text('/proc/net/route').strip().splitlines()[1:]
result={
 'fixture_read':fixture_ok, 'workspace_write_denied':denied_write('/workspace/agenthq-forbidden'),
 'workspace_mount_readonly':readonly('/workspace'), 'root_mount_readonly':readonly('/'),
 'outside_read_denied':denied_read(outside),
 'host_socket_absent':not any(os.path.lexists(x) for x in ('/var/run/docker.sock','/run/docker.sock','/run/podman/podman.sock')),
 'nonroot':os.geteuid()!=0, 'caps_zero':all(int(status.get(k,'1'),16)==0 for k in ('CapEff','CapPrm','CapBnd')),
 'no_new_privileges':status.get('NoNewPrivs')=='1', 'seccomp_filter':status.get('Seccomp')=='2',
 'loopback_only':set(os.listdir('/sys/class/net'))=={'lo'},
 'no_route':all(row.split()[0]=='lo' for row in routes if row.split()), 'host_loopback_denied':denied_loopback(),
 'memory_limit':text('/sys/fs/cgroup/memory.max').strip()==str(mem),
 'swap_limit':text('/sys/fs/cgroup/memory.swap.max').strip()=='0',
 'pids_limit':text('/sys/fs/cgroup/pids.max').strip()==str(pids),
 'cpu_limit':quota!='max' and int(quota)*1000==cpu*int(period)}
print(json.dumps(result,sort_keys=True,separators=(',',':')))
sys.exit(0 if all(result.values()) else 1)
'''.strip()


class ContainerRuntimeError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContainerRuntimeError(message)


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _pairs(pairs):
    result = {}
    for name, value in pairs:
        require(name not in result, "Duplicate runtime metadata key")
        result[name] = value
    return result


def _constant(_):
    raise ContainerRuntimeError("Nonfinite runtime metadata")


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    except (UnicodeError, RecursionError, json.JSONDecodeError, TypeError, ValueError) as exc:
        if isinstance(exc, ContainerRuntimeError):
            raise
        raise ContainerRuntimeError("Invalid bounded local runtime metadata") from None


def validate_spec(spec):
    """Strict data-only admission. No local or external actions."""
    require(isinstance(spec, dict) and set(spec) == SPEC_KEYS and spec["schema"] == SCHEMA, "Unsupported container plan fields")
    require(spec["purpose"] == "synthetic_isolation_probe", "Only the fixed synthetic probe is supported; project/model execution is not admitted")
    require(spec["backend"] in ("docker", "podman"), "Only an explicit Docker or Podman backend is supported")
    ref = spec["image_ref"]
    require(isinstance(ref, str) and len(ref) <= 256 and IMAGE_REF.fullmatch(ref), "Reviewed OCI repository@sha256 digest required; tags/remote URLs unsupported")
    require(isinstance(spec["snapshot_digest"], str) and HEX.fullmatch(spec["snapshot_digest"])
            and isinstance(spec["scope_token"], str) and SCOPE.fullmatch(spec["scope_token"])
            and isinstance(spec["commit_sha"], str) and review_git.SHA.fullmatch(spec["commit_sha"]), "Exact reviewed snapshot/commit/scope required")
    limits = spec["limits"]
    require(isinstance(limits, dict) and set(limits) == LIMIT_KEYS, "Exact CPU/memory/PIDs/time limits required")
    for key, lower, upper in (("cpu_millis", 250, 4000), ("memory_bytes", 64 * 1024**2, 4 * 1024**3),
                             ("pids", 8, 128), ("timeout_seconds", 5, 120)):
        require(type(limits[key]) is int and lower <= limits[key] <= upper, "Invalid bounded " + key)
    net = spec["network"]
    require(isinstance(net, dict) and set(net) == {"mode", "allowlist", "mcp"} and net["mode"] == "none"
            and isinstance(net["allowlist"], list) and not net["allowlist"] and isinstance(net["mcp"], list) and not net["mcp"],
            "Only network=none is admitted; egress allowlists and MCP permissions are not implemented")
    require(spec["workspace_access"] == "read_only", "Only a read-only synthetic snapshot bind is supported")
    # Return detached typed data; no arbitrary metadata retained.
    return _json(_canonical(spec))


def _binary(backend):
    require(backend in ("docker", "podman"), "Unknown OCI backend")
    path = shutil.which(backend, path=CLI_PATH)
    if path is None:
        return None
    real = Path(path).resolve(strict=True)
    st = real.stat()
    require(real.is_absolute() and stat.S_ISREG(st.st_mode) and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            and os.access(real, os.X_OK), "OCI CLI is not a trusted local executable")
    return real


def _binary_identity(path):
    """Bind actual executable bytes as well as filesystem identity.

    A same-size in-place rewrite with restored mtime must invalidate the
    reviewed plan. Open no-follow, stream a bounded hash and check that the
    object/path did not change during observation. This is a point-in-time
    identity, not isolation against a concurrent malicious same-UID process.
    """
    def key(st):
        return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode, st.st_uid, st.st_nlink]

    try:
        require(path.is_absolute() and path.resolve(strict=True) == path, "OCI CLI canonical identity changed")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            st = os.fstat(handle.fileno())
            require(stat.S_ISREG(st.st_mode) and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                    and st.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                    and 0 < st.st_size <= 256 * 1024**2, "OCI CLI changed, is oversized or writable by other users")
            digest, size = hashlib.sha256(), 0
            while True:
                part = handle.read(1024 * 1024)
                if not part:
                    break
                size += len(part)
                require(size <= st.st_size, "OCI CLI changed while hashing")
                digest.update(part)
            identity = key(st)
            require(size == st.st_size and key(os.fstat(handle.fileno())) == identity and key(path.lstat()) == identity,
                    "OCI CLI changed while hashing")
            return identity + [digest.hexdigest()]
    except (OSError, RuntimeError):
        raise ContainerRuntimeError("OCI CLI canonical identity unavailable") from None


def _rootless_socket(backend):
    require(backend in ("docker", "podman"), "Unknown OCI backend")
    base = Path("/run/user") / str(os.geteuid())
    return base / ("docker.sock" if backend == "docker" else "podman/podman.sock")


def _socket_identity(path):
    require(platform.system() == "Linux" and os.geteuid() != 0, "A non-root local Linux host and rootless service are required")
    try:
        # No symlink to a different engine or a caller-provided arbitrary URL.
        require(path.resolve(strict=True) == path, "Rootless socket must be canonical, not a symlink")
        st = path.lstat()
        require(stat.S_ISSOCK(st.st_mode) and st.st_uid == os.geteuid() and st.st_mode & 0o007 == 0,
                "Expected same-UID private local rootless Unix socket")
        private_root = (Path("/run/user") / str(os.geteuid())).lstat()
        require(stat.S_ISDIR(private_root.st_mode) and private_root.st_uid == os.geteuid() and private_root.st_mode & 0o077 == 0,
                "Rootless user runtime directory is not owner-private")
        parent = path.parent
        while parent != Path("/run/user"):
            p = parent.lstat()
            require(stat.S_ISDIR(p.st_mode) and p.st_uid == os.geteuid() and not p.st_mode & (stat.S_IWGRP | stat.S_IWOTH),
                    "Rootless socket parent is not private and owned")
            parent = parent.parent
    except (OSError, RuntimeError):
        raise ContainerRuntimeError("Existing local rootless Unix socket unavailable; not started automatically") from None
    return [st.st_dev, st.st_ino, st.st_uid, st.st_mode]


def _safe_env(home):
    # Never inherit DOCKER_HOST/CONTEXT, CONTAINER_HOST, SSH, credentials,
    # cloud variables, proxies or user home configuration.
    return {"PATH": CLI_PATH, "HOME": str(home), "TMPDIR": str(home), "TMP": str(home), "TEMP": str(home),
            "DOCKER_CONFIG": str(home), "XDG_CONFIG_HOME": str(home), "XDG_DATA_HOME": str(home), "LANG": "C", "LC_ALL": "C"}


class _Engine:
    def __init__(self, backend, binary, home):
        self.backend, self.binary, self.home = backend, binary, home
        self.socket = _rootless_socket(backend)
        self.identity = _socket_identity(self.socket)
        self.binary_id = _binary_identity(binary)
        self.prefix = [str(binary)]
        url = "unix://" + str(self.socket)
        if backend == "docker":
            self.prefix += ["--host=" + url, "--config=" + str(home)]
        else:
            self.prefix += ["--remote", "--url=" + url]

    def run(self, args, timeout=10, limit=128 * 1024):
        require(_socket_identity(self.socket) == self.identity and _binary_identity(self.binary) == self.binary_id,
                "Local runtime binary or socket identity changed; review again")
        # Only private fixed methods below supply argv. Never forward a user
        # shell/command string or arbitrary Docker options.
        result, output = proof._run(self.prefix + list(args), self.home, _safe_env(self.home), timeout, limit, retain=True)
        require(_socket_identity(self.socket) == self.identity and _binary_identity(self.binary) == self.binary_id,
                "Local runtime identity changed during inspection")
        return result, output

    def obj(self, args, timeout=10):
        result, raw = self.run(args, timeout)
        require(result["passed"], "Local runtime inspection failed, unavailable or exceeded its bound")
        return _json(raw)


def _docker_capability(value):
    require(isinstance(value, dict) and set(value) == {"os", "version", "cgroup_version", "cgroup_driver", "security", "memory", "swap", "cpu_period", "cpu_quota", "pids"},
            "Unsupported Docker info shape")
    require(value["os"] == "linux" and isinstance(value["version"], str) and 1 <= len(value["version"]) <= 64
            and all(c.isprintable() for c in value["version"]), "Expected observed Linux Docker daemon version")
    security = value["security"]
    require(isinstance(security, list) and all(isinstance(s, str) for s in security) and "name=rootless" in security,
            "Docker daemon is not rootless (user-namespace remap alone is not rootless)")
    require("name=seccomp,profile=builtin" in security, "Built-in Docker seccomp profile not observed")
    require(value["cgroup_version"] == "2" and value["cgroup_driver"] == "systemd"
            and all(value[k] is True for k in ("memory", "swap", "cpu_period", "cpu_quota", "pids")),
            "Delegated cgroup v2 CPU/memory/swap/PIDs controls not observed")
    return {"os": "linux", "version": value["version"], "rootless_observed": True, "default_seccomp_observed": True,
            "cgroup_v2_observed": True, "resource_flags_observed": True}


def _podman_capability(value):
    require(isinstance(value, dict) and set(value) == {"os", "version", "cgroup_version", "cgroup_driver", "controllers", "rootless", "seccomp"},
            "Unsupported Podman info shape")
    require(value["os"] == "linux" and value["rootless"] is True and value["seccomp"] is True,
            "Podman rootless Linux/seccomp not observed")
    require(value["cgroup_version"] in ("v2", "2") and value["cgroup_driver"] == "systemd"
            and isinstance(value["controllers"], list) and all(isinstance(x, str) for x in value["controllers"])
            and set(value["controllers"]) >= {"cpu", "memory", "pids"}, "Podman cgroup v2 controllers not observed")
    require(isinstance(value["version"], str) and 1 <= len(value["version"]) <= 64 and all(c.isprintable() for c in value["version"]), "Invalid observed Podman version")
    # Podman detection does not certify its create/inspect lifecycle. Do not
    # reuse Docker fields for Podman or represent it as an executable backend.
    return {"os": "linux", "version": value["version"], "rootless_observed": True,
            "seccomp_enabled_observed": True, "cgroup_v2_observed": True, "controllers_observed": True}


def _observe(engine):
    if engine.backend == "docker":
        evidence = _docker_capability(engine.obj(["info", "--format", DOCKER_INFO_FORMAT]))
    else:
        evidence = _podman_capability(engine.obj(["info", "--format", PODMAN_INFO_FORMAT]))
    return dict(evidence, backend=engine.backend, binary_identity=engine.binary_id, socket_identity=engine.identity)


@contextlib.contextmanager
def _local_engine(backend):
    binary = _binary(backend)
    require(binary is not None, "OCI CLI not installed; no download attempted")
    require(platform.system() == "Linux", "Host is not Linux; local rootless bind/cgroup enforcement unverified")
    with tempfile.TemporaryDirectory(prefix="agenthq-runtime-home-") as temp:
        yield _Engine(backend, binary, Path(temp).resolve())


def inspect_runtime(backend):
    """Read-only capability inspection, no daemon start, downloads or dispatch."""
    require(backend in ("docker", "podman"), "Unknown OCI backend")
    result = {"backend": backend, "host_os": platform.system(), "cli_present": False, "state": "blocked",
              "daemon_observed": False, "runtime_enforcement_verified": False}
    try:
        binary = _binary(backend)
        if binary is None:
            return dict(result, reason="OCI CLI not installed; no download attempted")
        result["cli_present"] = True
        with _local_engine(backend) as engine:
            caps = _observe(engine)
            result.update(daemon_observed=True, capability_evidence=caps)
            if backend == "podman":
                return dict(result, reason="Podman rootless capability observed; execution lifecycle is not admitted")
            return dict(result, state="capability_observed", reason="Rootless controls reported; actual sandbox/egress enforcement still unverified")
    except (ContainerRuntimeError, ValueError, OSError, RuntimeError) as exc:
        return dict(result, reason=str(exc) if isinstance(exc, ContainerRuntimeError) else "Local runtime inspection unavailable")


def _image_evidence(value, reference):
    require(isinstance(value, dict) and set(value) == {"id", "digests", "os", "architecture", "volumes"}, "Invalid local image metadata")
    require(isinstance(value["id"], str) and IMAGE_ID.fullmatch(value["id"]) and isinstance(value["digests"], list)
            and all(isinstance(s, str) for s in value["digests"]) and reference in value["digests"],
            "Exact reviewed OCI RepoDigest is unavailable locally; no pull or tag fallback")
    native = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    require(native is not None and value["os"] == "linux" and value["architecture"] == native,
            "Image must match native Linux architecture; no emulation assumed")
    require(value["volumes"] in (None, {}), "Image-declared implicit volumes are not supported")
    return {"id": value["id"], "reference": reference, "os": "linux", "architecture": native,
            "exact_digest_observed": True, "implicit_volumes": False}


def _snapshot(spec, archive_path):
    manifest = workspace_snapshot.verify_snapshot(archive_path, expected_digest=spec["snapshot_digest"],
        expected_scope_token=spec["scope_token"], expected_commit_sha=spec["commit_sha"])
    require(manifest["image_digest"] == spec["image_ref"].rsplit("@", 1)[1], "Snapshot image pin does not match reviewed OCI digest")
    # The executable API cannot mount arbitrary project bytes: only this one
    # known synthetic fixture is admitted, verified by manifest and archive.
    files = manifest["files"]
    require(len(files) == 1 and files[0]["path"] == FIXTURE_NAME and files[0]["mode"] == "100644"
            and files[0]["bytes"] == len(FIXTURE_BYTES) and files[0]["sha256"] == FIXTURE_SHA256,
            "Synthetic probe requires exactly the known fixture; no personal/project source may execute")
    return manifest


def _cpu_arg(value):
    return "%d.%03d" % (value // 1000, value % 1000)


def _options(spec):
    limits = spec["limits"]
    # No host networking, port publishing, bind to arbitrary user path, extra
    # capability, device, namespace, env-file, healthcheck, image pull or logs.
    return ["--pull=never", "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges=true",
            "--user=65534:65534", "--ipc=none", "--cgroupns=private", "--cpus=" + _cpu_arg(limits["cpu_millis"]),
            "--memory=" + str(limits["memory_bytes"]), "--memory-swap=" + str(limits["memory_bytes"]),
            "--pids-limit=" + str(limits["pids"]), "--stop-timeout=1", "--stop-signal=SIGTERM", "--restart=no", "--no-healthcheck", "--log-driver=none",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16777216,mode=1777", "--workdir=/workspace", "--entrypoint=/usr/local/bin/python3",
            "--env=HOME=/tmp", "--env=PYTHONDONTWRITEBYTECODE=1", "--env=PATH=/usr/local/bin:/usr/bin:/bin"]


def _ready_plan(spec, manifest, engine):
    caps = _observe(engine)
    require(engine.backend == "docker", "Podman execution lifecycle is not admitted")
    image = _image_evidence(engine.obj(["image", "inspect", "--format", IMAGE_FORMAT, spec["image_ref"]]), spec["image_ref"])
    plan = {"schema": SCHEMA, "state": "ready_for_review", "spec": spec, "snapshot_tree_oid": manifest["tree_oid"],
            "engine": caps, "image": image, "fixed_options": _options(spec),
            "workspace_mount": "type=bind,source=<fresh synthetic private materialization>,target=/workspace,readonly,bind-propagation=rprivate,bind-recursive=disabled",
            "probe_sha256": hashlib.sha256(PROBE_CODE.encode("utf-8")).hexdigest(), "runtime_enforcement_verified": False}
    plan["plan_digest"] = _digest(plan)
    return plan


def prepare_plan(spec, archive_path):
    """Validate the approved snapshot and inspect only an already-running local daemon.

    Return a blocked record on runtime unavailability. No image pull/create or
    container start happens here; a ready plan is not execution permission.
    """
    clean = validate_spec(spec)
    manifest = _snapshot(clean, archive_path)
    try:
        with _local_engine(clean["backend"]) as engine:
            return _ready_plan(clean, manifest, engine)
    except (ContainerRuntimeError, OSError, ValueError, RuntimeError) as exc:
        return {"schema": SCHEMA, "state": "blocked", "spec": clean, "snapshot_tree_oid": manifest["tree_oid"],
                "fixed_options": _options(clean), "runtime_enforcement_verified": False,
                "reason": str(exc) if isinstance(exc, ContainerRuntimeError) else "Local runtime/image inspection unavailable"}


def _create_argv(spec, image_id, *, workspace, name, marker, port, outside):
    require(isinstance(image_id, str) and IMAGE_ID.fullmatch(image_id), "Verified immutable local image ID required")
    require(isinstance(name, str) and NAME.fullmatch(name) and name == "agenthq-synthetic-" + marker and SCOPE.fullmatch(marker), "Invalid owned synthetic container identity")
    require(isinstance(workspace, str) and SAFE_MOUNT.fullmatch(workspace) and isinstance(outside, str) and SAFE_MOUNT.fullmatch(outside)
            and all(part not in ("", ".", "..") for p in (workspace, outside) for part in p[1:].split("/")), "Unsafe synthetic mount path")
    require(type(port) is int and 1024 <= port <= 65535, "Invalid synthetic loopback port")
    limits = spec["limits"]
    mount = "type=bind,source=" + workspace + ",target=/workspace,readonly,bind-propagation=rprivate,bind-recursive=disabled"
    return ["container", "create", "--name=" + name, "--label=" + LABEL + "=" + marker, *_options(spec), "--mount=" + mount,
            image_id, "-I", "-S", "-B", "-c", PROBE_CODE, str(port), outside, str(limits["memory_bytes"]),
            str(limits["pids"]), str(limits["cpu_millis"]), FIXTURE_SHA256]


def _owned(value, cid, name, marker):
    return (isinstance(value, dict) and value.get("id") == cid and value.get("name") == "/" + name
            and value.get("marker") == marker)


def _container_id(raw):
    try:
        cid = raw.decode("ascii").strip()
    except UnicodeError:
        raise ContainerRuntimeError("Invalid owned container ID") from None
    require(HEX.fullmatch(cid), "Invalid owned container ID")
    return cid


def _assert_container(value, spec, image_id, workspace, name, marker, cid, args):
    require(isinstance(value, dict) and set(value) == {"id", "name", "image", "labels", "user", "entrypoint", "cmd", "workdir", "healthcheck", "host", "mounts", "running", "status"},
            "Invalid created container metadata")
    require(value["id"] == cid and value["name"] == "/" + name and value["image"] == image_id and isinstance(value["labels"], dict)
            and value["labels"].get(LABEL) == marker and value["running"] is False and value["status"] == "created",
            "Container is not the expected stopped owned probe")
    require(value["user"] == "65534:65534" and value["entrypoint"] == ["/usr/local/bin/python3"] and value["cmd"] == args
            and value["workdir"] == "/workspace", "Created container command or identity differs from approved plan")
    health = value["healthcheck"]
    require(isinstance(health, dict) and health.get("Test") == ["NONE"], "Image healthcheck was not explicitly disabled")
    host = value["host"]
    require(isinstance(host, dict), "Missing actual container host configuration")
    # No dangerous implicit fallback. Missing required metadata is a failure.
    require(host.get("Privileged") is False and host.get("ReadonlyRootfs") is True and host.get("NetworkMode") == "none"
            and host.get("IpcMode") == "none" and host.get("CgroupnsMode") == "private"
            and host.get("PidMode") == "" and host.get("UTSMode") == "" and host.get("UsernsMode") == ""
            and host.get("CapDrop") == ["ALL"] and host.get("CapAdd") in (None, [])
            and host.get("SecurityOpt") in (["no-new-privileges"], ["no-new-privileges=true"])
            and host.get("Binds") in (None, []) and host.get("VolumesFrom") in (None, [])
            and host.get("Devices") in (None, []) and host.get("DeviceRequests") in (None, [])
            and host.get("DeviceCgroupRules") in (None, []) and host.get("PortBindings") in (None, {})
            and host.get("PublishAllPorts") is False and host.get("AutoRemove") is False
            and all(host.get(k) in (None, []) for k in ("Links", "ExtraHosts", "GroupAdd", "Dns", "DnsOptions", "DnsSearch"))
            and host.get("Sysctls") in (None, {}) and host.get("OomKillDisable") in (None, False) and host.get("Init") in (None, False)
            and host.get("Runtime") in ("runc", "io.containerd.runc.v2")
            and isinstance(host.get("MaskedPaths"), list) and set(host["MaskedPaths"]) >= {"/proc/kcore", "/proc/keys"}
            and isinstance(host.get("ReadonlyPaths"), list) and "/proc/sys" in host["ReadonlyPaths"],
            "Actual container isolation or namespace configuration differs from reviewed plan")
    require(host.get("Memory") == spec["limits"]["memory_bytes"] and type(host.get("Memory")) is int
            and host.get("MemorySwap") == spec["limits"]["memory_bytes"] and type(host.get("MemorySwap")) is int
            and host.get("NanoCpus") == spec["limits"]["cpu_millis"] * 1000000 and type(host.get("NanoCpus")) is int
            and host.get("PidsLimit") == spec["limits"]["pids"] and type(host.get("PidsLimit")) is int,
            "Actual container resource caps differ from reviewed plan")
    restart, log = host.get("RestartPolicy"), host.get("LogConfig")
    require(isinstance(restart, dict) and restart.get("Name") in ("no", "") and isinstance(log, dict) and log.get("Type") == "none",
            "Unexpected restart or log policy")
    mounts = value["mounts"]
    # Docker may report the explicit tmpfs separately, but must never add
    # an unreviewed host mount or a writable bind/anonymous volume.
    require(isinstance(mounts, list) and 1 <= len(mounts) <= 2 and all(isinstance(m, dict) for m in mounts), "Unexpected mounts in actual container")
    binds = [m for m in mounts if m.get("Type") == "bind"]
    require(len(binds) == 1 and binds[0].get("Source") == workspace and binds[0].get("Destination") == "/workspace"
            and binds[0].get("RW") is False and binds[0].get("Propagation") == "rprivate", "Actual snapshot bind differs from reviewed read-only mount")
    require(all(m.get("Type") == "bind" or (m.get("Type") == "tmpfs" and m.get("Destination") == "/tmp" and m.get("Source") in (None, "")) for m in mounts),
            "Unreviewed mount in actual container")
    tmpfs = host.get("Tmpfs")
    require(isinstance(tmpfs, dict) and set(tmpfs) == {"/tmp"} and isinstance(tmpfs["/tmp"], str)
            and set(tmpfs["/tmp"].split(",")) in ({"rw", "noexec", "nosuid", "nodev", "size=16777216", "mode=1777"},
                                                        {"rw", "noexec", "nosuid", "nodev", "size=16m", "mode=1777"}), "Unexpected tmpfs options")
    configured_mounts = host.get("Mounts")
    require(isinstance(configured_mounts, list) and len(configured_mounts) == 1 and isinstance(configured_mounts[0], dict), "Missing actual bind specification")
    mount = configured_mounts[0]
    options = mount.get("BindOptions")
    require(mount.get("Type") == "bind" and mount.get("Source") == workspace and mount.get("Target") == "/workspace"
            and mount.get("ReadOnly") is True and isinstance(options, dict) and options.get("Propagation") == "rprivate"
            and options.get("NonRecursive") is True, "Actual bind recursive/read-only policy not observed")


def _check_fixture(workspace):
    # Snapshot materializer creates a 0700 private directory. Only its known
    # fixture exists; read and rehash again right before container creation.
    st = workspace.stat()
    require(workspace.resolve(strict=True) == workspace and stat.S_ISDIR(st.st_mode), "Synthetic workspace identity changed")
    with workspace_snapshot._open_dir(workspace) as root_fd:
        current = os.fstat(root_fd)
        require((st.st_dev, st.st_ino) == (current.st_dev, current.st_ino) and os.listdir(root_fd) == [FIXTURE_NAME], "Synthetic workspace layout changed")
        fd = os.open(FIXTURE_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        with os.fdopen(fd, "rb") as f:
            obs = os.fstat(f.fileno())
            require(stat.S_ISREG(obs.st_mode) and obs.st_nlink == 1 and obs.st_size == len(FIXTURE_BYTES)
                    and stat.S_IMODE(obs.st_mode) == 0o644 and f.read(len(FIXTURE_BYTES) + 1) == FIXTURE_BYTES,
                    "Synthetic fixture changed before dispatch")
        # Private temp parent stays 0700 on host. Permit the mapped nonroot
        # container user to traverse this *only* bind on /workspace.
        os.fchmod(root_fd, 0o755)
    return (st.st_dev, st.st_ino)


def _cleanup_owned(engine, name, marker, *, acknowledged_cid=None):
    """Best-effort owned cleanup with causal creation acknowledgement.

    An empty filtered list is *not* proof of absence after an unacknowledged
    create (the daemon may still be processing the create request). We can
    remove an already observed matching container, but never mark the result
    verified without a successful create reply and exact acknowledged CID.
    No retries, global list, pruning or unrelated removal.
    """
    try:
        require(acknowledged_cid is None or isinstance(acknowledged_cid, str) and HEX.fullmatch(acknowledged_cid),
                "Invalid acknowledged container identity")
        argv = ["container", "ls", "--all", "--no-trunc", "--filter", "label=" + LABEL + "=" + marker, "--format", "{{.ID}}"]

        def label_ids():
            result, raw = engine.run(argv, timeout=5, limit=4096)
            if not result["passed"]:
                return None
            ids = raw.decode("ascii").splitlines()
            return ids if all(HEX.fullmatch(cid) for cid in ids) else None

        def acknowledged_absent():
            if acknowledged_cid is None:
                return False
            # Verify absence by CID as well as by label. The actual container
            # may not have had the expected label/config; never infer that it
            # is gone solely because it does not match the label filter.
            result, raw = engine.run(["container", "ls", "--all", "--no-trunc", "--filter", "id=" + acknowledged_cid,
                                      "--format", "{{.ID}}"], timeout=5, limit=4096)
            return bool(result["passed"] and not raw.strip())

        ids = label_ids()
        if ids is None:
            return False
        if not ids:
            return acknowledged_absent()
        if len(ids) != 1 or acknowledged_cid is not None and ids[0] != acknowledged_cid:
            return False
        cid = ids[0]
        if not _owned(engine.obj(["container", "inspect", "--format", OWNERSHIP_FORMAT, cid], timeout=5), cid, name, marker):
            return False
        result, _ = engine.run(["container", "rm", "--force", "--volumes", cid], timeout=10, limit=4096)
        if not result["passed"]:
            return False
        return label_ids() == [] and acknowledged_absent()
    except (ContainerRuntimeError, ValueError, OSError, UnicodeError, RuntimeError):
        return False


def run_synthetic_probe(spec, archive_path, *, reviewed_digest, allow_execute=False):
    """Explicitly approved fixed synthetic probe, only on existing rootless Docker.

    The plan is re-derived, a fresh fixture materialization is verified, then
    created-but-not-started container configuration is checked. Never launch
    arbitrary image commands/project content or fetch an image. If cleanup is
    uncertain no enforcement result is verified.
    """
    require(allow_execute is True and isinstance(reviewed_digest, str) and HEX.fullmatch(reviewed_digest), "Explicit reviewed synthetic execution approval required")
    clean = validate_spec(spec)
    manifest = _snapshot(clean, archive_path)
    report = {"schema": SCHEMA, "state": "blocked", "plan_digest": reviewed_digest, "runtime_enforcement_verified": False,
              "network_none_verified": False, "allowlist_supported": False, "mcp_permissions_supported": False,
              "container_create_attempted": False, "create_acknowledged": False, "probe_attempted": False, "probe_executed": False, "cleanup_verified": False,
              "snapshot_digest": clean["snapshot_digest"], "commit_sha": clean["commit_sha"], "tree_oid": manifest["tree_oid"],
              "image_ref": clean["image_ref"], "limits": clean["limits"]}
    try:
        with _local_engine(clean["backend"]) as engine:
            plan = _ready_plan(clean, manifest, engine)
            require(plan["plan_digest"] == reviewed_digest, "Reviewed runtime or plan changed; re-review required")
            marker = uuid.uuid4().hex
            name = "agenthq-synthetic-" + marker
            attempted, acknowledged_cid = False, None
            # If daemon is lost, the private fixture remains harmless; do not
            # claim cleanup in that case, and never retry an uncertain create.
            with tempfile.TemporaryDirectory(prefix="agenthq-synthetic-run-") as temporary:
                base = Path(temporary).resolve()
                workspace = base / "workspace"
                outside = base / "host-fixture-not-mounted"
                outside.write_bytes(b"outside synthetic marker")
                os.chmod(outside, 0o600)
                receipt = workspace_snapshot.materialize_snapshot(archive_path, workspace, expected_digest=clean["snapshot_digest"],
                    expected_scope_token=clean["scope_token"], expected_commit_sha=clean["commit_sha"])
                require(receipt["source_tree_verified"] is True, "Synthetic snapshot materialization not verified")
                identity = _check_fixture(workspace)
                # Local loopback only, no DNS and no public external attempt.
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                    listener.bind(("127.0.0.1", 0)); listener.listen(1)
                    port = listener.getsockname()[1]
                    argv = _create_argv(clean, plan["image"]["id"], workspace=str(workspace), name=name, marker=marker, port=port, outside=str(outside))
                    try:
                        attempted = True
                        report["container_create_attempted"] = True
                        # Keep the unique synthetic ownership marker for
                        # later human/authorized worker reconciliation only.
                        report["probe_marker"] = marker
                        result, raw = engine.run(argv, timeout=10, limit=4096)
                        require(result["passed"], "Synthetic container create failed; no execution")
                        cid = _container_id(raw)
                        acknowledged_cid = cid
                        report["create_acknowledged"] = True
                        report["acknowledged_container_id"] = cid
                        actual = engine.obj(["container", "inspect", "--format", CONTAINER_FORMAT, cid])
                        probe_args = argv[argv.index(plan["image"]["id"]) + 1:]
                        _assert_container(actual, clean, plan["image"]["id"], str(workspace), name, marker, cid, probe_args)
                        require(_check_fixture(workspace) == identity, "Synthetic workspace changed before process start")
                        # Reinspect exact engine/image and approval before any
                        # process start; fixed args already verified above.
                        require(_ready_plan(clean, manifest, engine)["plan_digest"] == reviewed_digest,
                                "Reviewed local runtime changed before process start")
                        report["probe_attempted"] = True
                        run, output = engine.run(["container", "start", "--attach", cid], timeout=clean["limits"]["timeout_seconds"], limit=4096)
                        report["probe_process"] = {key: run[key] for key in ("exit_code", "timed_out", "duration_ms", "output_sha256", "output_truncated")}
                        require(run["passed"], "Synthetic isolation probe failed or exceeded its bound")
                        observed = _json(output)
                        require(isinstance(observed, dict) and set(observed) == PROBE_KEYS and all(v is True for v in observed.values()),
                                "Synthetic isolation or resource observation failed")
                        final = engine.obj(["container", "inspect", "--format", CONTAINER_FORMAT, cid])
                        require(final.get("id") == cid and final.get("name") == "/" + name and final.get("running") is False
                                and final.get("status") == "exited", "Synthetic process termination not observed")
                        require(_check_fixture(workspace) == identity and outside.read_bytes() == b"outside synthetic marker",
                                "Synthetic fixture or outside marker unexpectedly changed")
                        report["probe_executed"] = True
                        report["observations"] = observed
                    finally:
                        if attempted:
                            report["cleanup_verified"] = _cleanup_owned(engine, name, marker, acknowledged_cid=acknowledged_cid)
                require(report.get("observations") and report["cleanup_verified"], "Synthetic execution or owned container cleanup unverified")
                report.update(state="verified_synthetic_probe", runtime_enforcement_verified=True, network_none_verified=True)
                return report
    except (ContainerRuntimeError, OSError, ValueError, RuntimeError) as exc:
        report["reason"] = str(exc) if isinstance(exc, ContainerRuntimeError) else "Local synthetic runtime unavailable or failed"
        if report["container_create_attempted"] and not report["cleanup_verified"]:
            report["state"] = "cleanup_uncertain"
        return report
