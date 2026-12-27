"""Optional VM runtime preflight. No boot, allocation, deletion or provider calls.

This version binds a reviewed exact local VM intent and distinguishes metadata
presence from actual isolation. No verified VM adapter is installed by this
module; launches remain blocked even on hosts reporting a virtualization API.
"""
import copy
import hashlib
import hmac
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import subprocess
import time

from . import project_picker, review_git, runtime_manifest, workspace_context, workspace_snapshot

SCHEMA = 1
MAX_IMAGE_BYTES = 16 * 1024**3
IMAGE_HASH_SECONDS = 30
_SAFE_SEARCH_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
_PROVIDERS = {"apple-vz": (), "tart": ("tart",), "lima": ("limactl",),
              "qemu": ("qemu-system-aarch64", "qemu-system-x86_64")}
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_IMG = re.compile(r"sha256:[a-f0-9]{64}\Z")
_INSTANCE = re.compile(r"agenthq-vm-[a-f0-9]{32}\Z")


class VMError(ValueError):
    """Fixed safe reason code; no raw request, paths, secrets or output."""


def _need(ok, reason):
    if not ok:
        raise VMError(reason)


def _fields(value, names):
    _need(type(value) is dict and set(value) == set(names.split()), "invalid_vm_fields")


def _int(value, minimum, maximum):
    _need(type(value) is int and minimum <= value <= maximum, "invalid_vm_limit")
    return value


def _hex(value, pattern):
    _need(type(value) is str and pattern.fullmatch(value), "invalid_vm_digest")
    return value


def _digest(value):
    return hashlib.sha256(runtime_manifest.canonical(value)).hexdigest()


def capabilities():
    """Read only host capability metadata, no user VM discovery or tool execution.

    Never run `tart list`, `limactl list`, QEMU, or a virtualization framework
    boot operation. CLI names are checked in fixed system install locations,
    not caller PATH. Apple hypervisor query is one bounded fixed metadata call.
    No image, network, guest privilege or adapter is proven by these results.
    """
    system = platform.system()
    arch = platform.machine()
    framework = (system == "Darwin" and
        Path("/System/Library/Frameworks/Virtualization.framework").is_dir())
    hypervisor = "not_assessed"
    if system == "Darwin":
        hypervisor = "unknown"
        try:
            probe = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.hv_support"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"PATH":os.defpath,"LC_ALL":"C"}, timeout=2, check=False)
            if probe.returncode == 0 and probe.stdout.strip() in (b"0",b"1"):
                hypervisor = "reported_supported" if probe.stdout.strip()==b"1" else "reported_unsupported"
        except (OSError, subprocess.SubprocessError):
            pass
    backends = []
    for key, names in _PROVIDERS.items():
        installed = [name for name in names if shutil.which(name,path=_SAFE_SEARCH_PATH)]
        metadata_present = bool(installed) if key != "apple-vz" else bool(framework)
        backends.append(dict(provider=key, metadata_present=metadata_present, executable_names=installed,
                             adapter_implemented=False, actual_launch_verified=False,
                             isolation_verified=False, network_none_verified=False))
    # Host strings are metadata, not trusted input to a command.
    return dict(schema=SCHEMA, source="local_host_metadata_only", os=system if system in ("Darwin","Linux","Windows") else "other",
                architecture=arch if arch in ("arm64","aarch64","x86_64","AMD64") else "other",
                apple_virtualization_framework_present=bool(framework), apple_hypervisor=hypervisor,
                providers=backends, vm_enumeration_performed=False, vm_execution_performed=False)


def validate_request(request):
    """Closed version-1 policy grammar, not evidence that a guest enforces it."""
    _fields(request, "schema project_id commit_sha snapshot_manifest_digest provider image_digest image_format limits network host_mounts secrets clipboard destroy_policy")
    _need(type(request["schema"]) is int and request["schema"] == SCHEMA, "unsupported_vm_schema")
    _int(request["project_id"],1,2**63-1)
    _hex(request["commit_sha"],review_git.SHA)
    _hex(request["snapshot_manifest_digest"],_SHA256)
    _need(type(request["provider"]) is str and request["provider"] in _PROVIDERS, "unsupported_vm_provider")
    _hex(request["image_digest"],_IMG)
    _need(type(request["image_format"]) is str and request["image_format"] in ("raw-file","qcow2-file"),
          "unsupported_image_format")
    lim=request["limits"]
    _fields(lim,"vcpus memory_mib disk_mib deadline_seconds max_proof_bytes")
    _int(lim["vcpus"],1,16)
    _int(lim["memory_mib"],512,32768)
    _int(lim["disk_mib"],1024,131072)
    _int(lim["deadline_seconds"],1,3600)
    _int(lim["max_proof_bytes"],1,16*1024*1024)
    _need(type(request["network"]) is str and request["network"] == "none" and type(request["host_mounts"]) is list and request["host_mounts"] == []
          and type(request["secrets"]) is list and request["secrets"] == [] and request["clipboard"] is False,
          "unsupported_vm_access")
    _need(type(request["destroy_policy"]) is str and request["destroy_policy"] == "always-owned-instance", "destroy_policy_required")
    return copy.deepcopy(request)


def _canonical(value):
    try:
        path = Path(value)
        _need(path.is_absolute() and path.resolve(strict=True) == path,"noncanonical_vm_path")
        return path
    except (OSError, RuntimeError, TypeError, ValueError):
        raise VMError("noncanonical_vm_path") from None


def _stat_key(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _directory(path):
    try:
        st=path.lstat()
        _need(stat.S_ISDIR(st.st_mode) and not path.is_symlink() and path.resolve(strict=True)==path,
              "vm_root_changed")
        return [str(path),st.st_dev,st.st_ino]
    except (OSError, RuntimeError):
        raise VMError("vm_root_changed") from None


def _file(path):
    try:
        st=path.lstat()
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not path.is_symlink()
              and path.resolve(strict=True)==path,"vm_file_changed")
        return [str(path),*_stat_key(st)]
    except (OSError, RuntimeError):
        raise VMError("vm_file_changed") from None


def _inside(child,parent):
    return child==parent or parent in child.parents


def _separate(a,b):
    return not _inside(a,b) and not _inside(b,a)


def _inspect_image(path, expected, disk_mib):
    """Read only a caller-selected regular file, never a VM bundle or URL.

    A content hash does not verify boot configuration, image format, virtual
    size, source authenticity, credentials inside the guest, or that a provider
    can use this file. No unapproved image discovery or download.
    """
    if path is None:
        return dict(state="not_supplied",content_sha256=None,bytes=None,identity=None,boot_verified=False)
    before=_file(path)
    try:
        _need(os.name=="posix" and hasattr(os,"O_NOFOLLOW"),"image_verification_unsupported")
        deadline=time.monotonic()+IMAGE_HASH_SECONDS
        digest=hashlib.sha256()
        with os.fdopen(os.open(str(path),os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),"rb") as handle:
            st=os.fstat(handle.fileno())
            _need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=MAX_IMAGE_BYTES
                  and st.st_size<=disk_mib*1024**2 and [str(path),*_stat_key(st)]==before,
                  "image_size_or_identity_invalid")
            count=0
            while True:
                _need(time.monotonic()<deadline,"image_hash_timeout")
                part=handle.read(1024*1024)
                if not part:break
                count+=len(part)
                _need(count<=st.st_size,"image_changed")
                digest.update(part)
            _need(count==st.st_size and _stat_key(os.fstat(handle.fileno()))==_stat_key(st)
                  and _file(path)==before,"image_changed")
        value="sha256:"+digest.hexdigest()
        _need(hmac.compare_digest(value,expected),"image_digest_mismatch")
        return dict(state="content_hash_matched",content_sha256=value,bytes=count,identity=before,boot_verified=False)
    except VMError:
        raise
    except (OSError,RuntimeError):
        raise VMError("image_unavailable") from None


def _blocked(plan_digest, reason, *, source_verified=False, image_verified=False, reviewed=False):
    """Unsupported/denied/blocked never emits a fake VM, execution or cleanup receipt."""
    return dict(schema=SCHEMA,state="blocked",reason=reason,plan_digest=plan_digest,
                exact_plan_review_matched=reviewed,source_snapshot_verified=source_verified,
                image_content_verified=image_verified,boot_verified=False,executed=False,
                vm_allocated=False,actual_vm_identity=None,os_sandbox=False,network_none_enforced=False,
                resource_limits_enforced=False,destroyed=None,proof_retained=False,proof_receipt=None)


class VMIntent:
    """One private reviewed intent, not an actual instance or durable job lease.

    A future native adapter must implement and independently prove life-cycle,
    copy-on-write image/owned identity/resource/network limits and exact owner
    cleanup. This version offers no create/start/stop/delete action at all.
    """
    def __init__(self, request, *, scope_token, snapshot_archive, image_path, disposable_root, proof_root):
        self._request=validate_request(request)
        self._scope=_hex(scope_token,workspace_snapshot.TOKEN)
        self._archive=_canonical(snapshot_archive)
        self._image=None if image_path is None else _canonical(image_path)
        self._disposable=_canonical(disposable_root)
        self._proof=_canonical(proof_root)
        self._instance="agenthq-vm-"+secrets.token_hex(16)
        self._plan=None

    @property
    def plan(self):
        return copy.deepcopy(self._plan)

    @property
    def plan_digest(self):
        return _digest(["agenthq-vm-intent/1",self._plan])

    @property
    def status(self):
        return self._status(self._plan,reviewed=False)

    def _status(self,plan,reviewed):
        backend=next(item for item in plan["host"]["providers"] if item["provider"]==plan["request"]["provider"])
        image_observed=plan["image"]["state"]=="content_hash_matched"
        # Never report a provider as ready solely from metadata. Show the real
        # blocker for this request, and keep both capability/image states visible.
        reason=("vm_provider_metadata_absent" if not backend["metadata_present"] else
                "vm_image_not_supplied" if not image_observed else "native_vm_adapter_not_implemented")
        return _blocked(_digest(["agenthq-vm-intent/1",plan]),reason,source_verified=True,
                        image_verified=image_observed,reviewed=reviewed)

    def _observe(self,conn):
        request=validate_request(self._request)
        pid=request["project_id"]
        _need(not conn.in_transaction,"vm_preflight_outside_transaction_required")
        try:
            row=project_picker.require_scope(conn,pid,self._scope)
            repo=workspace_context.repo(row)
            root=_directory(repo)
            disposable, proof=_directory(self._disposable),_directory(self._proof)
            archive=_file(self._archive)
            _need(len({tuple(root[1:]),tuple(disposable[1:]),tuple(proof[1:])}) == 3 and
                  _separate(repo,self._disposable) and _separate(repo,self._proof) and
                  _separate(self._disposable,self._proof) and
                  not _inside(self._archive,repo) and not _inside(self._archive,self._disposable)
                  and not _inside(self._archive,self._proof), "vm_roots_not_separate")
            if self._image is not None:
                _need(self._image != self._archive and not _inside(self._image,repo) and
                      not _inside(self._image,self._disposable) and not _inside(self._image,self._proof),
                      "vm_image_not_separate")
            # This is a generated planned resource label, NOT provider-returned
            # resource identity. No claim, directory creation, clone or boot.
            _need(_INSTANCE.fullmatch(self._instance) and
                  not os.path.lexists(self._disposable/self._instance) and
                  not os.path.lexists(self._proof/self._instance),"planned_instance_collision")
            manifest=workspace_snapshot.verify_for_project(conn,pid,self._scope,str(self._archive),
                      expected_digest=request["snapshot_manifest_digest"],expected_commit_sha=request["commit_sha"])
            sha=review_git.commit(repo,request["commit_sha"])
            tree=review_git.git(repo,"rev-parse","--verify",sha+"^{tree}").decode("ascii").strip()
            _need(tree==manifest["tree_oid"],"vm_snapshot_tree_mismatch")
            _need(manifest["image_digest"]==request["image_digest"],"vm_snapshot_image_pin_mismatch")
            image=_inspect_image(self._image,request["image_digest"],request["limits"]["disk_mib"])
            _need(_directory(repo)==root and _directory(self._disposable)==disposable and _directory(self._proof)==proof
                  and _file(self._archive)==archive, "vm_scope_or_path_changed")
            project_picker.require_scope(conn,pid,self._scope)
            return dict(schema=SCHEMA,request=request,scope_sha256=hashlib.sha256(self._scope.encode()).hexdigest(),
                        repository_identity=root,tree_oid=tree,snapshot_archive_identity=archive,
                        image=image,disposable_root_identity=disposable,proof_root_identity=proof,
                        planned_instance_id=self._instance,
                        lifecycle={"base_image_handling":"immutable_copy_required", "cleanup_required_on":
                        ["success","failure","cancel","deadline"],"cleanup_uncertain":"quarantine_no_reuse",
                        "proof_handling":"bounded_host_retained_outside_guest_no_host_mount"},
                        host=capabilities(), execution_adapter="not_implemented")
        except VMError:
            raise
        except (ValueError,OSError,RuntimeError,UnicodeError):
            raise VMError("vm_source_scope_or_snapshot_unavailable") from None

    def attempt(self, conn, reviewed_digest, *, allow_execute=False):
        """Re-observe an explicitly approved intent; always fail closed in v1.

        Even an exact digest/consent is insufficient without a real tested
        adapter and signed queue authorization. No budget or approval is
        consumed, no spawn or VM lifecycle side effect is possible here.
        """
        if allow_execute is not True:
            return _blocked(self.plan_digest,"explicit_vm_execution_review_required")
        try:
            _hex(reviewed_digest,_SHA256)
            current=self._observe(conn)
            digest=_digest(["agenthq-vm-intent/1",current])
            if not hmac.compare_digest(digest,reviewed_digest) or not hmac.compare_digest(digest,self.plan_digest):
                return _blocked(self.plan_digest,"vm_reviewed_plan_changed")
            return self._status(current,reviewed=True)
        except VMError as exc:
            return _blocked(self.plan_digest,str(exc))


def prepare(conn, request, *, scope_token, snapshot_archive, image_path=None, disposable_root, proof_root):
    """Exact B source and optional image content preflight; no effects or consent."""
    intent=VMIntent(request,scope_token=scope_token,snapshot_archive=snapshot_archive,
                    image_path=image_path,disposable_root=disposable_root,proof_root=proof_root)
    intent._plan=intent._observe(conn)
    return intent
