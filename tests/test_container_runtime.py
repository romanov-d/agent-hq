"""Offline validator contracts plus honest local capability detection.

Synthetic metadata validates parsers and fixed plans, never marks a runtime
sandbox verified. No daemon is started; no image pulled; no project executed.
"""
import copy
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from agenthq import container_runtime as runtime, core, project_picker, workspace_snapshot


class PlanValidation(unittest.TestCase):
    def spec(self):
        return {"schema": runtime.SCHEMA, "purpose": "synthetic_isolation_probe", "backend": "docker",
                "image_ref": "docker.io/library/python@sha256:" + "a" * 64, "snapshot_digest": "b" * 64,
                "scope_token": "c" * 32, "commit_sha": "d" * 40,
                "limits": {"cpu_millis": 500, "memory_bytes": 128 * 1024**2, "pids": 32, "timeout_seconds": 20},
                "network": {"mode": "none", "allowlist": [], "mcp": []}, "workspace_access": "read_only"}

    def test_strict_data_only_limits_and_egress_deny(self):
        base = self.spec()
        validated = runtime.validate_spec(base)
        self.assertEqual(validated, base)
        validated["limits"]["pids"] = 42
        self.assertEqual(base["limits"]["pids"], 32)
        edits = [dict(base, command=["sh", "-c", "fixture"]), dict(base, env={"KEY": "fixture"}), dict(base, mounts=[]),
                 dict(base, socket="tcp://example.invalid:2375"), dict(base, argv=["--privileged"]), dict(base, purpose="project"),
                 dict(base, backend="auto"), dict(base, image_ref="python:latest"), dict(base, image_ref="https://example.invalid/image@sha256:" + "a" * 64),
                 dict(base, image_ref="-bad@sha256:" + "a" * 64), dict(base, image_ref="repo/../image@sha256:" + "a" * 64),
                 dict(base, workspace_access="read_write"), dict(base, network={"mode": "host", "allowlist": [], "mcp": []}),
                 dict(base, network={"mode": "none", "allowlist": ["example.invalid"], "mcp": []}),
                 dict(base, network={"mode": "none", "allowlist": [], "mcp": ["server"]}),
                 dict(base, network={"mode": "none", "allowlist": [], "mcp": [], "dns": "127.0.0.1"}),
                 dict(base, snapshot_digest="tag"), dict(base, commit_sha="HEAD"), dict(base, scope_token="x" * 32)]
        for key, invalid in (("cpu_millis", 0), ("cpu_millis", 5000), ("cpu_millis", True), ("memory_bytes", 1),
                             ("memory_bytes", 5 * 1024**3), ("pids", 0), ("pids", 129), ("timeout_seconds", 121), ("timeout_seconds", False)):
            edits.append(dict(base, limits=dict(base["limits"], **{key: invalid})))
        for index, value in enumerate(edits):
            with self.subTest(case=index), self.assertRaises(runtime.ContainerRuntimeError):
                runtime.validate_spec(value)

    def args(self):
        spec = runtime.validate_spec(self.spec())
        marker = "1" * 32
        name = "agenthq-synthetic-" + marker
        image = "sha256:" + "2" * 64
        workspace = "/tmp/private/workspace"
        outside = "/tmp/private/outside"
        argv = runtime._create_argv(spec, image, workspace=workspace, name=name, marker=marker, port=49152, outside=outside)
        return spec, marker, name, image, workspace, outside, argv

    def test_fixed_argv_has_no_host_access_and_no_raw_shell(self):
        spec, marker, name, image, workspace, outside, argv = self.args()
        self.assertEqual(argv[:2], ["container", "create"])
        self.assertEqual(argv.count("--pull=never"), 1)
        for required in ("--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges=true",
                         "--user=65534:65534", "--cpus=0.500", "--memory=134217728", "--memory-swap=134217728", "--pids-limit=32",
                         "--ipc=none", "--cgroupns=private", "--no-healthcheck", "--log-driver=none", "--restart=no"):
            self.assertIn(required, argv)
        self.assertEqual([x for x in argv if x.startswith("--mount=")], ["--mount=type=bind,source=" + workspace + ",target=/workspace,readonly,bind-propagation=rprivate,bind-recursive=disabled"])
        self.assertEqual(argv[argv.index(image)+1:argv.index(image)+6], ["-I", "-S", "-B", "-c", runtime.PROBE_CODE])
        self.assertNotIn("--privileged", argv)
        self.assertFalse(any(x.startswith(("--cap-add", "--device", "--env-file", "--publish", "--volumes-from", "--userns=host", "--pid=host")) for x in argv))
        self.assertNotIn("docker.sock", " ".join(argv[:argv.index(image)]))
        for path in ("/tmp/with,evil=rw", "/tmp/../foo", "../relative", "/tmp/contains spaces", "/tmp/a\nb"):
            with self.subTest(path=path), self.assertRaises(runtime.ContainerRuntimeError):
                runtime._create_argv(spec, image, workspace=path, name=name, marker=marker, port=49152, outside=outside)
        self.assertEqual(runtime._safe_env(Path("/tmp/private"))["HOME"], "/tmp/private")
        for forbidden in ("DOCKER_HOST", "DOCKER_CONTEXT", "CONTAINER_HOST", "SSH_AUTH_SOCK", "ANTHROPIC_API_KEY", "HTTP_PROXY"):
            self.assertNotIn(forbidden, runtime._safe_env(Path("/tmp/private")))

    def docker_info(self):
        return {"os": "linux", "version": "synthetic-parser-only", "cgroup_version": "2", "cgroup_driver": "systemd",
                "security": ["name=seccomp,profile=builtin", "name=rootless"], "memory": True, "swap": True,
                "cpu_period": True, "cpu_quota": True, "pids": True}

    def test_capability_validator_rejects_rootful_missing_controls_and_custom_seccomp(self):
        sample = self.docker_info()
        admitted = runtime._docker_capability(sample)  # parsing only; not a runtime observation
        self.assertTrue(admitted["rootless_observed"])
        for change in ({"security": ["name=seccomp,profile=builtin", "name=userns"]}, {"security": ["name=rootless", "name=seccomp,profile=custom"]},
                       {"cgroup_version": "1"}, {"cgroup_driver": "none"}, {"memory": False}, {"swap": False},
                       {"pids": "true"}, {"cpu_period": False}, {"cpu_quota": False}, {"os": "windows"}):
            with self.subTest(change=change), self.assertRaises(runtime.ContainerRuntimeError):
                runtime._docker_capability(dict(sample, **change))
        podman = {"os": "linux", "version": "synthetic-parser-only", "cgroup_version": "v2", "cgroup_driver": "systemd",
                  "controllers": ["cpu", "memory", "pids"], "rootless": True, "seccomp": True}
        self.assertTrue(runtime._podman_capability(podman)["rootless_observed"])
        for change in ({"rootless": False}, {"controllers": ["cpu"]}, {"seccomp": False}, {"cgroup_version": "v1"}):
            with self.subTest(change=change), self.assertRaises(runtime.ContainerRuntimeError):
                runtime._podman_capability(dict(podman, **change))
        with self.assertRaises(runtime.ContainerRuntimeError):
            runtime._json(b'{"a":1,"a":2}')

    def test_local_image_validator_requires_exact_reviewed_digest_and_no_implicit_volume(self):
        ref = self.spec()["image_ref"]
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
        if arch is None:
            self.skipTest("Unknown native architecture")
        sample = {"id": "sha256:" + "e" * 64, "digests": [ref], "os": "linux", "architecture": arch, "volumes": None}
        self.assertEqual(runtime._image_evidence(sample, ref)["reference"], ref)
        for change in ({"id": "tag"}, {"digests": ["python:latest"]}, {"digests": []}, {"os": "windows"},
                       {"architecture": "arm64" if arch == "amd64" else "amd64"}, {"volumes": {"/data": {}}}):
            with self.subTest(change=change), self.assertRaises(runtime.ContainerRuntimeError):
                runtime._image_evidence(dict(sample, **change), ref)

    def container_metadata(self):
        spec, marker, name, image, workspace, outside, argv = self.args()
        cid = "3" * 64
        cmd = argv[argv.index(image)+1:]
        host = {"Privileged": False, "ReadonlyRootfs": True, "NetworkMode": "none", "IpcMode": "none", "CgroupnsMode": "private",
                "PidMode": "", "UTSMode": "", "UsernsMode": "", "CapDrop": ["ALL"], "CapAdd": None,
                "SecurityOpt": ["no-new-privileges=true"], "Binds": None, "VolumesFrom": None, "Devices": [], "DeviceRequests": None,
                "DeviceCgroupRules": None, "PortBindings": {}, "PublishAllPorts": False, "AutoRemove": False, "Runtime": "runc",
                "MaskedPaths": ["/proc/kcore", "/proc/keys"], "ReadonlyPaths": ["/proc/sys"], "Memory": spec["limits"]["memory_bytes"],
                "MemorySwap": spec["limits"]["memory_bytes"], "NanoCpus": spec["limits"]["cpu_millis"] * 1000000, "PidsLimit": spec["limits"]["pids"],
                "RestartPolicy": {"Name": "no"}, "LogConfig": {"Type": "none"},
                "Tmpfs": {"/tmp": "rw,noexec,nosuid,nodev,size=16777216,mode=1777"},
                "Mounts": [{"Type": "bind", "Source": workspace, "Target": "/workspace", "ReadOnly": True,
                            "BindOptions": {"Propagation": "rprivate", "NonRecursive": True}}]}
        value = {"id": cid, "name": "/" + name, "image": image, "labels": {runtime.LABEL: marker}, "user": "65534:65534",
                 "entrypoint": ["/usr/local/bin/python3"], "cmd": cmd, "workdir": "/workspace", "healthcheck": {"Test": ["NONE"]},
                 "host": host, "mounts": [{"Type": "bind", "Source": workspace, "Destination": "/workspace", "RW": False, "Propagation": "rprivate"}],
                 "running": False, "status": "created"}
        return value, spec, image, workspace, name, marker, cid, cmd

    def test_created_container_validator_rejects_every_unsafe_fixture(self):
        value, *args = self.container_metadata()
        runtime._assert_container(value, *args)  # structural contract ONLY
        for key, bad in (("Privileged", True), ("NetworkMode", "host"), ("ReadonlyRootfs", False), ("CapDrop", []),
                         ("CapAdd", ["NET_ADMIN"]), ("SecurityOpt", ["seccomp=unconfined"]), ("Binds", ["/var/run/docker.sock:/var/run/docker.sock"]),
                         ("Devices", [{"PathOnHost": "/dev/sda"}]), ("PidMode", "host"), ("UsernsMode", "host"), ("CgroupnsMode", "host"),
                         ("Memory", 0), ("MemorySwap", -1), ("PidsLimit", -1), ("NanoCpus", 0), ("PublishAllPorts", True),
                         ("PortBindings", {"80/tcp": [{"HostPort": "80"}]}), ("RestartPolicy", {"Name": "always"}),
                         ("LogConfig", {"Type": "json-file"}), ("Runtime", "unreviewed"), ("MaskedPaths", []),
                         ("Mounts", []), ("Tmpfs", {"/tmp": "rw"}), ("ExtraHosts", ["host:1.2.3.4"])):
            bad_value = copy.deepcopy(value); bad_value["host"][key] = bad
            with self.subTest(key=key), self.assertRaises(runtime.ContainerRuntimeError):
                runtime._assert_container(bad_value, *args)
        for mutate in (lambda v: v["mounts"][0].update(RW=True), lambda v: v["mounts"][0].update(Source="/var/run/docker.sock"),
                       lambda v: v["host"]["Mounts"][0]["BindOptions"].update(NonRecursive=False),
                       lambda v: v["mounts"].append({"Type": "volume", "Destination": "/host"}),
                       lambda v: v.update(user="0"), lambda v: v.update(cmd=["sh"]), lambda v: v.update(running=True),
                       lambda v: v.update(healthcheck={"Test": ["CMD", "sh"]})):
            bad_value = copy.deepcopy(value); mutate(bad_value)
            with self.assertRaises(runtime.ContainerRuntimeError):
                runtime._assert_container(bad_value, *args)
        self.assertTrue(runtime._owned({"id": args[5], "name": "/" + args[3], "marker": args[4]}, args[5], args[3], args[4]))
        self.assertFalse(runtime._owned({"id": args[5], "name": "/other", "marker": args[4]}, args[5], args[3], args[4]))

    def test_same_size_mtime_rewrite_invalidates_oci_cli_before_any_command(self):
        # A plain temporary fixture stands in for executable bytes. Neither
        # Docker nor any subprocess is invoked, even as a negative test.
        with tempfile.TemporaryDirectory(prefix="agenthq-cli-identity-") as temp:
            binary = Path(temp).resolve() / "fake-cli"
            binary.write_bytes(b"first executable bytes")
            binary.chmod(0o755)
            before = binary.stat()
            identity = runtime._binary_identity(binary)
            self.assertEqual(identity[4], before.st_ctime_ns)
            self.assertEqual(identity[-1], hashlib.sha256(binary.read_bytes()).hexdigest())
            self.assertEqual(runtime._binary_identity(binary), identity)
            binary.write_bytes(b"other executable bytes")
            os.utime(binary, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = runtime._binary_identity(binary)
            self.assertEqual(after[:4], identity[:4])  # exact same dev/inode/size/mtime
            self.assertNotEqual(after[-1], identity[-1])
            self.assertNotEqual(after, identity)
            engine = object.__new__(runtime._Engine)
            engine.binary, engine.binary_id = binary, identity
            engine.socket, engine.identity = Path(temp) / "fixture-socket", [1, 2, 3, 4]
            with mock.patch.object(runtime, "_socket_identity", return_value=engine.identity), \
                    mock.patch.object(runtime.proof, "_run", side_effect=AssertionError("no process invocation")) as launch:
                with self.assertRaisesRegex(runtime.ContainerRuntimeError, "identity changed"):
                    engine.run(["info"])
                launch.assert_not_called()
            link = Path(temp).resolve() / "alias"
            link.symlink_to(binary)
            with self.assertRaises(runtime.ContainerRuntimeError):
                runtime._binary_identity(link)

    def test_cleanup_state_contract_unacknowledged_create_never_verified(self):
        # Pure causal state contract, never a real container or runtime test.
        marker, cid = "a" * 32, "b" * 64
        name = "agenthq-synthetic-" + marker
        ok = {"passed": True}
        owner = {"id": cid, "name": "/" + name, "marker": marker}
        # A daemon may still process create after the client timed out. An
        # empty label query is insufficient to say no container exists.
        engine = mock.Mock()
        engine.run.return_value = (ok, b"")
        self.assertFalse(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=None))
        self.assertEqual(engine.run.call_count, 1)
        engine.obj.assert_not_called()
        # If a late container is visible, exact owned cleanup is reasonable
        # best-effort, but the unacknowledged create still stays uncertain.
        engine = mock.Mock()
        engine.run.side_effect = [(ok, (cid + "\n").encode()), (ok, b""), (ok, b"")]
        engine.obj.return_value = owner
        self.assertFalse(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=None))
        self.assertEqual(engine.run.call_args_list[1].args[0], ["container", "rm", "--force", "--volumes", cid])
        self.assertEqual(engine.run.call_count, 3)
        # Successful acknowledged CID plus absence by both label and exact
        # ID is the minimal safe structural completion condition.
        engine = mock.Mock()
        engine.run.side_effect = [(ok, b""), (ok, b"")]
        self.assertTrue(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=cid))
        self.assertIn("id=" + cid, engine.run.call_args_list[1].args[0])
        # An acknowledged actual container with no matching marker might be
        # misconfigured or unowned. Never claim cleanup or remove this CID.
        engine = mock.Mock()
        engine.run.side_effect = [(ok, b""), (ok, (cid + "\n").encode())]
        self.assertFalse(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=cid))
        self.assertEqual(engine.run.call_count, 2)
        engine.obj.assert_not_called()
        # When both ownership and acknowledgement match, force remove only
        # that CID; check both queries after removal. Wrong marker/ID blocks.
        engine = mock.Mock()
        engine.run.side_effect = [(ok, (cid + "\n").encode()), (ok, b""), (ok, b""), (ok, b"")]
        engine.obj.return_value = owner
        self.assertTrue(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=cid))
        self.assertEqual(engine.run.call_args_list[1].args[0], ["container", "rm", "--force", "--volumes", cid])
        self.assertIn("id=" + cid, engine.run.call_args_list[3].args[0])
        engine = mock.Mock()
        engine.run.return_value = (ok, ("c" * 64 + "\n").encode())
        self.assertFalse(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=cid))
        self.assertEqual(engine.run.call_count, 1)
        engine.obj.assert_not_called()
        engine = mock.Mock()
        engine.run.return_value = (ok, (cid + "\n").encode())
        engine.obj.return_value = dict(owner, marker="c" * 32)
        self.assertFalse(runtime._cleanup_owned(engine, name, marker, acknowledged_cid=cid))
        self.assertEqual(engine.run.call_count, 1)


@unittest.skipUnless(shutil.which("git"), "Git required for synthetic source fixture")
class OfflineAdmission(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agenthq-container-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.env = {"PATH": os.defpath, "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.repo / runtime.FIXTURE_NAME).write_bytes(runtime.FIXTURE_BYTES)
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic fixture only")
        conn = core.connect(str(self.root / "fixture.db")); self.addCleanup(conn.close)
        self.conn = conn
        project = project_picker.import_root(conn, str(self.repo))
        self.project = project
        self.sha = self.git("rev-parse", "HEAD").strip()
        self.image = "docker.io/library/python@sha256:" + "e" * 64
        self.archive = self.root / "source.zip"
        manifest = workspace_snapshot.create_snapshot(conn, project["id"], project["scope_token"], self.sha, self.archive,
                                                      image_digest=self.image.rsplit("@",1)[1])
        self.spec = PlanValidation().spec()
        self.spec.update(image_ref=self.image, snapshot_digest=manifest["manifest_digest"], scope_token=project["scope_token"], commit_sha=self.sha)

    def git(self, *args):
        return subprocess.check_output([shutil.which("git"), "-C", str(self.repo), *args], env=self.env,
                                       stderr=subprocess.STDOUT, text=True, timeout=15)

    def test_snapshot_matches_reviewed_pin_and_only_known_synthetic_fixture(self):
        self.assertEqual(runtime._snapshot(runtime.validate_spec(self.spec), self.archive)["commit_sha"], self.sha)
        for edit in ({"image_ref": "repo/image@sha256:" + "b" * 64}, {"snapshot_digest": "a" * 64},
                     {"scope_token": "a" * 32}, {"commit_sha": "a" * len(self.sha)}):
            with self.subTest(edit=edit), mock.patch.object(runtime, "_local_engine", side_effect=AssertionError("capability inspection must not run")), self.assertRaises(ValueError):
                runtime.prepare_plan(dict(self.spec, **edit), self.archive)
        other = self.root / "not-probe.zip"
        (self.repo / "other.txt").write_text("Synthetic but not the admitted probe", encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "Alternate fixture")
        sha = self.git("rev-parse", "HEAD").strip()
        man = workspace_snapshot.create_snapshot(self.conn, self.project["id"], self.project["scope_token"], sha, other,
                                                image_digest=self.image.rsplit("@", 1)[1])
        with mock.patch.object(runtime, "_local_engine", side_effect=AssertionError("capability inspection must not run")), self.assertRaisesRegex(runtime.ContainerRuntimeError, "known fixture"):
            runtime.prepare_plan(dict(self.spec, snapshot_digest=man["manifest_digest"], commit_sha=sha), other)

    def test_live_capability_report_never_claims_enforcement_and_probe_is_approval_gated(self):
        # Actual read-only detection in this environment, never start/pull.
        for backend in ("docker", "podman"):
            status = runtime.inspect_runtime(backend)
            self.assertFalse(status["runtime_enforcement_verified"])
            self.assertIn(status["state"], ("blocked", "capability_observed"))
        if platform.system() != "Linux":
            actual = runtime.prepare_plan(self.spec, self.archive)
            self.assertEqual(actual["state"], "blocked")
            self.assertFalse(actual["runtime_enforcement_verified"])
            self.assertNotIn("plan_digest", actual)
            self.assertIn("not Linux", actual["reason"] if actual["spec"]["backend"] == "docker" and shutil.which("docker", path=runtime.CLI_PATH) else "Host not Linux")
        # Do not call execute on an unreviewed digest or try a fake image.
        with self.assertRaisesRegex(runtime.ContainerRuntimeError, "approval"):
            runtime.run_synthetic_probe(self.spec, self.archive, reviewed_digest="a" * 64)
        with self.assertRaises(runtime.ContainerRuntimeError):
            runtime.run_synthetic_probe(self.spec, self.archive, reviewed_digest="no", allow_execute=True)
        if platform.system() != "Linux":
            blocked = runtime.run_synthetic_probe(self.spec, self.archive, reviewed_digest="a" * 64, allow_execute=True)
            self.assertEqual(blocked["state"], "blocked")
            self.assertFalse(blocked["container_create_attempted"])
            self.assertFalse(blocked["create_acknowledged"])
            self.assertFalse(blocked["probe_attempted"])
            self.assertFalse(blocked["probe_executed"])
            self.assertFalse(blocked["network_none_verified"])
            self.assertFalse(blocked["allowlist_supported"])
            self.assertFalse(blocked["mcp_permissions_supported"])

    def test_fresh_materialized_fixture_rechecked_without_execution(self):
        manifest = runtime._snapshot(self.spec, self.archive)
        workspace = self.root / "fresh"
        receipt = workspace_snapshot.materialize_snapshot(self.archive, workspace, expected_digest=manifest["manifest_digest"],
            expected_scope_token=manifest["scope_token"], expected_commit_sha=manifest["commit_sha"])
        self.assertTrue(receipt["source_tree_verified"])
        identity = runtime._check_fixture(workspace)
        self.assertEqual(identity, (workspace.stat().st_dev, workspace.stat().st_ino))
        # Parent is private despite the isolated bind root being traversable
        # by a mapped nonroot container user when actually used.
        (workspace / runtime.FIXTURE_NAME).write_bytes(b"not approved")
        with self.assertRaises(runtime.ContainerRuntimeError):
            runtime._check_fixture(workspace)
        self.assertEqual((self.repo / runtime.FIXTURE_NAME).read_bytes(), runtime.FIXTURE_BYTES)


if __name__ == "__main__":
    unittest.main()
