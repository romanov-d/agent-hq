"""Exact-commit, non-executing check plans for reviewed development playbooks."""
import hashlib
import platform
from pathlib import PurePosixPath
import shutil

from . import artifact_workbench as git, playbook_catalog as playbooks, runtime_manifest, stack_detection as stacks

SCHEMA=1
ADAPTER_VERSION="1.0.1"
# Only trusted fixed metadata is eligible. These argv DESCRIBE optional version
# probes; this module never runs them or any repository/package script.
PROBES={
    "python": ("python3","--version"), "node": ("node","--version"),
    "rust": ("rustc","--version"), "cargo": ("cargo","--version"),
    "go": ("go","version"), "swift": ("swift","--version"),
    "php": ("php","--version"), "ruby": ("ruby","--version"),
    "xcode": ("xcodebuild","-version"), "adb": ("adb","version"),
    "java": ("java","-version"), "flutter": ("flutter",),
    "dart": ("dart","--version"), "cmake": ("cmake","--version"),
    "docker": ("docker","--version"), "terraform": ("terraform",),
}
# Select a target EXPLICITLY; do not infer a build target from a dependency.
# A target here means the reviewed environment category, not a specific
# Xcode scheme, Android build variant, actual endpoint, account, or device.
DESKTOP=("macos","linux","windows")
IOS=("ios-simulator","ios-device")
ANDROID=("android-emulator","android-device")
MOBILE=IOS+ANDROID
WEB=("web-browser",)
SERVICE=("local-service",)
LOCAL=("local-fixture",)
TARGETS={
    "mobile-ios": IOS, "mobile-android": ANDROID,
    "mobile-react-native": MOBILE, "mobile-expo": MOBILE,
    "mobile-flutter": MOBILE+WEB+DESKTOP, "mobile-mixed": MOBILE,
    "web-app": WEB, "web-platform": WEB+SERVICE, "backend-api": SERVICE,
    "data-integrity": LOCAL+SERVICE, "integration-resilience": LOCAL+SERVICE,
    "ai-eval": LOCAL, "desktop": DESKTOP, "cli-tool": LOCAL+DESKTOP,
    "public-api-library": LOCAL+DESKTOP, "telegram-product": ("telegram-bot","telegram-mini-app"),
    "infra-runbook": ("local-infra-fixture",), "browser-extension": ("browser-extension",),
    "python-project": LOCAL+DESKTOP+SERVICE, "rust-project": LOCAL+DESKTOP+SERVICE,
    "go-project": LOCAL+DESKTOP+SERVICE, "swift-project": LOCAL+DESKTOP,
    "native-project": LOCAL+DESKTOP,
}
# Every published gate gets a typed adapter. Even those with version-probe
# prerequisites still require substantive evidence; a version never passes a gate.
# qa_plan is a pointer into the existing reviewed test workflow, not a runner.
ADAPTERS={
    "mobile-ios": ("toolchain","human-device","human-release"),
    "mobile-android": ("toolchain","human-device","human-release"),
    "mobile-react-native": ("toolchain","native-integration","human-release"),
    "mobile-expo": ("runtime-contract","native-integration","human-release"),
    "mobile-flutter": ("toolchain","native-integration","human-release"),
    "mobile-mixed": ("toolchain","native-integration"),
    "web-app": ("browser-evidence","browser-evidence","human-release"),
    "web-platform": ("contract-evidence","qa-evidence"),
    "backend-api": ("contract-evidence","qa-evidence","recovery-evidence"),
    "data-integrity": ("data-reconciliation","qa-evidence","human-review"),
    "integration-resilience": ("human-review","qa-evidence","human-external"),
    "ai-eval": ("eval-evidence","eval-evidence","human-review"),
    "desktop": ("contract-evidence","native-integration","human-release"),
    "cli-tool": ("qa-evidence","qa-evidence"),
    "public-api-library": ("contract-evidence","qa-evidence","human-release"),
    "telegram-product": ("qa-evidence","qa-evidence","human-external"),
    "infra-runbook": ("human-review","recovery-evidence","human-release"),
    "browser-extension": ("human-review","browser-evidence","human-release"),
    "python-project": ("toolchain","qa-evidence"),
    "rust-project": ("toolchain","qa-evidence"),
    "go-project": ("toolchain","qa-evidence"),
    "swift-project": ("toolchain","qa-evidence"),
    "native-project": ("toolchain","qa-evidence"),
}
# When an ecosystem is unobserved we do not invent a binary or dependency. A
# manually selected language or native platform still names its own prerequisites.
PACK_TOOLS={
    "mobile-ios": ("xcode",), "mobile-android": ("java","adb"),
    "mobile-react-native": ("node",), "mobile-expo": ("node",),
    "mobile-flutter": ("flutter","dart"), "mobile-mixed": (),
    "python-project": ("python",), "rust-project": ("rust","cargo"),
    "go-project": ("go",), "swift-project": ("swift",), "native-project": ("cmake",),
}
STACK_TOOLS={
    "node": ("node",),"react": ("node",),"nextjs": ("node",),"vue": ("node",),
    "svelte": ("node",),"angular": ("node",),"node-api": ("node",),"nestjs": ("node",),
    "react-native": ("node",),"expo": ("node",),"electron": ("node",),
    "python": ("python",),"fastapi": ("python",),"django": ("python",),"flask": ("python",),
    "rust": ("rust","cargo"),"rust-api": ("rust","cargo"),"rust-cli": ("rust","cargo"),
    "go": ("go",),"go-api": ("go",),"swift": ("swift",),"ios": ("xcode",),
    "android": ("java","adb"),"kotlin-multiplatform": ("java",),
    "jvm": ("java",),"spring": ("java",),"flutter": ("flutter","dart"),"dart": ("dart",),
    "docker": ("docker",),"terraform": ("terraform",),"cpp": ("cmake",),
    "tauri": ("rust","cargo"),
    "php": ("php",),"laravel": ("php",),"ruby": ("ruby",),"rails": ("ruby",),
}
# Stable gate IDs prevent a reordered catalog from silently changing the
# meaning of a typed adapter. LANG gates are reused intentionally.
GATE_PREFIX={
    "mobile-ios":"IOS","mobile-android":"AND","mobile-react-native":"RN",
    "mobile-expo":"EXPO","mobile-flutter":"FLUT","mobile-mixed":"MIX",
    "web-app":"WEB","web-platform":"WP","backend-api":"API","data-integrity":"DATA",
    "integration-resilience":"INT","ai-eval":"AI","desktop":"DESK","cli-tool":"CLI",
    "public-api-library":"SDK","telegram-product":"TG","infra-runbook":"INFRA",
    "browser-extension":"EXT","python-project":"LANG","rust-project":"LANG",
    "go-project":"LANG","swift-project":"LANG","native-project":"LANG",
}
ADVICE={
    "toolchain":"Review canonical executable, exact version, installed SDK and dependency cache before any isolated test.",
    "runtime-contract":"Verify compatible runtime/channel/build identifiers against the exact installed binary; never promote an OTA here.",
    "human-device":"Independent device evidence for hardware, lifecycle, permissions and accessibility; simulator is not a physical device.",
    "human-release":"Human reviews exact artifact, signing and distribution policy; no publication or deployment here.",
    "native-integration":"Observed synthetic native runtime/build evidence required for the selected target; tool presence or JS tests cannot pass.",
    "browser-evidence":"Observed local browser and responsive/keyboard/permission flow; no real-service browser session assumed.",
    "contract-evidence":"Exact scoped contract and negative authorization evidence required.",
    "qa-evidence":"Review existing test proposals and exact proof receipts; unsupported native/package runners stay unverified.",
    "recovery-evidence":"Prove isolated recovery with synthetic records and scoped artifacts; no live changes here.",
    "data-reconciliation":"Require matching authoritative input/period/units and actual reconciled reports; sample values are not live.",
    "human-review":"Independent review of this exact scope, requirements and evidence.",
    "human-external":"External account/action is a separate authorized human check; no calls made.",
    "eval-evidence":"Frozen local corpus, baseline and hold-out evaluation required; no live model call here.",
}

def _flutter_target_rules():
    # The source playbook is immutable. Interpret native release instructions
    # conditionally against the explicit web or desktop target, not the whole
    # Flutter project. Mobile release requirements remain separate.
    rules={
        ("FLUT-02","web-browser"):("browser-evidence",
            "Observe the Flutter web build and primary browser journey, plugins, keyboard, network and lifecycle. Native build or device evidence is separate."),
        ("FLUT-03","web-browser"):("human-release",
            "Review exact web assets, runtime configuration and deployment approval. Native signing or physical-device gates belong to separate native targets."),
    }
    for desktop in DESKTOP:
        rules[("FLUT-02",desktop)]=("native-integration",
            "Observe the selected desktop OS build and launch, plugins, keyboard, network and lifecycle. Evidence on another OS or mobile device is separate.")
        rules[("FLUT-03",desktop)]=("human-release",
            "Review exact desktop artifact, packaging, signing when applicable and distribution approval. Mobile signing and physical-device gates are separate.")
    return rules

TARGET_CHECKS={"mobile-flutter":_flutter_target_rules()}

class CheckPlanError(ValueError):
    """Safe fixed reason; no raw scope token, commands or source contents."""

def _need(ok,message):
    if not ok: raise CheckPlanError(message)

def _digest(v):
    return hashlib.sha256(runtime_manifest.canonical(v)).hexdigest()

def catalog():
    """All reviewed pack/gate pairs, not execution capability or installation."""
    _need(set(TARGETS)==set(ADAPTERS)==set(GATE_PREFIX)==set(playbooks.PACKS),"playbook adapter coverage changed")
    result=[]
    for pack in playbooks.catalog():
        key=pack["id"]
        gates=playbooks.PACKS[key][1]
        types=ADAPTERS[key]
        _need(len(gates)==len(types) and set(types)<=set(ADVICE)
              and all(g.startswith("%s-%02d: "%(GATE_PREFIX[key],i+1)) for i,g in enumerate(gates)),
              "playbook gate adapter coverage changed")
        rows=[]
        for g,mode in zip(gates,types):
            gate=g.split(": ",1)[0]
            overrides={target:dict(adapter=adapter,evidence_required=evidence)
                       for (gate_id,target),(adapter,evidence) in TARGET_CHECKS.get(key,{}).items()
                       if gate_id==gate}
            _need(set(overrides)<=set(TARGETS[key]) and all(v["adapter"] in ADVICE for v in overrides.values()),
                  "target check adapter coverage changed")
            rows.append(dict(id=gate,guidance=g,adapter=mode,review_required=True,target_overrides=overrides))
        result.append(dict(pack=key,playbook_digest=pack["digest"],playbook_version=pack["version"],
                           targets=list(TARGETS[key]),gates=rows))
    return result

def _component(value):
    _need(type(value) is str and len(value)<=256,"explicit safe component root required")
    if value==".":return value
    try:
        _need(git._safe_path(value)==value and str(PurePosixPath(value))==value,
              "explicit safe component root required")
        _need(not any(p.startswith(".") or p in stacks.EXCLUDED for p in PurePosixPath(value).parts),
              "component outside supported source roots")
    except ValueError:
        raise CheckPlanError("explicit safe component root required") from None
    return value

def _tools(pack,target,observed,probe):
    names=set(PACK_TOOLS.get(pack,()))
    if target in IOS or (pack=="mobile-flutter" and target=="macos"):names.add("xcode")
    if target in ANDROID:names.update(("java","adb"))
    # Only allow ecosystem executables derived from the selected component.
    for stack in observed:names.update(STACK_TOOLS.get(stack,()))
    rows=[]
    host=platform.system() if probe else None
    for name in sorted(names):
        argv=PROBES[name]
        if name=="xcode" and probe and host!="Darwin":
            status="missing";reason="requires_macOS"
        elif not probe:
            status="unverified";reason="not_probed"
        else:
            # PATH presence only. No path is returned; symlink, SDK, toolchain,
            # canonical executable and version remain unverified.
            status="present" if shutil.which(argv[0]) else "missing"
            reason="path_lookup_only" if status=="present" else "not_found_on_path"
        # Flutter may initialize/cache tooling and Terraform may check for
        # updates even for a version query. Offer no command in those cases.
        rows.append(dict(id=name,command=list(argv) if len(argv)>1 else None,tool=argv[0],status=status,basis=reason,
                         version_verified=False,executable_reviewed=False,sdk_verified=False,
                         execution_authorized=False))
    return rows

def plan(conn,project_id,scope_token,commit_sha,*,pack,target,component_root,probe_local_tools=False):
    """Bound read-only plan. No command line input, SDK probes or effects."""
    _need(type(pack) is str and pack in TARGETS,"unknown playbook")
    _need(type(target) is str and target in TARGETS[pack],"explicit supported target required")
    _need(type(probe_local_tools) is bool,"invalid local lookup option")
    root=_component(component_root)
    entry=next(item for item in catalog() if item["pack"]==pack)
    budget=git._budget()
    repo,identity=git._scope(conn,project_id,scope_token,budget)
    sha=git._commit(repo,commit_sha,budget)
    detection=stacks.detect(conn,project_id,scope_token,sha)
    budget=git._budget()
    _need(git._scope(conn,project_id,scope_token,budget)==(repo,identity),"repository changed during check planning")
    tree=git._tree(repo,sha,budget)
    # An explicitly selected nested root must exist in the exact Git tree.
    # A symlink/gitlink alone isn't a source component. No working-tree scan.
    prefix=root+"/" if root!="." else ""
    _need(root=="." or any(path.startswith(prefix) and mode in ("100644","100755")
             and kind=="blob" for path,mode,kind,_ in tree),"component not present at reviewed commit")
    component=next((c for c in detection["components"] if c["root"]==root),None)
    observed=component["stacks"] if component else []
    evidence=[x for x in component["evidence"] if stacks.PACKS.get(x.get("stack"))==pack] if component else []
    # Terraform lockfile presence is recognized by stack_detection without a
    # stack field on the evidence row.
    if pack=="infra-runbook" and component and "terraform" in observed:
        evidence.extend(v for v in component["evidence"] if v["signal"]=="lockfile_presence" and "terraform" in v["path"] and v not in evidence)
    declared_pack=pack in {stacks.PACKS[s] for s in observed}
    incomplete=bool(detection["unknowns"] or detection["omitted_unknowns"] or detection["omitted_manifests"])
    inferable=pack in set(stacks.PACKS.values())
    manifest_status="present" if declared_pack else "unverified" if incomplete or not inferable else "missing"
    tools=_tools(pack,target,observed,probe_local_tools)
    # Link to existing reviewed QA proposals only where conventional language
    # recognition is relevant. It does not execute or even generate those tests.
    qa_ref="agenthq.qa_plan.generate" if any(set(STACK_TOOLS.get(s,())) & {"node","python"} for s in observed) else None
    checks=[]
    for gate in entry["gates"]:
        details=gate["target_overrides"].get(target,{})
        adapter=details.get("adapter",gate["adapter"])
        check={k:v for k,v in gate.items() if k!="target_overrides"}
        check["adapter"]=adapter
        checks.append(dict(check,status="human" if adapter.startswith("human-") else "unverified",
                           evidence_required=details.get("evidence_required",ADVICE[adapter]),
                           existing_adapter=qa_ref if adapter=="qa-evidence" else None,
                           result="not_observed",execution_authorized=False))
    rev=git._revision(conn,project_id,scope_token,repo,identity,sha,budget)
    # Do not silently combine observations from different heads/registrations.
    _need(all(rev[k]==detection[k] for k in ("commit","head_commit","stale")),"repository changed during check planning")
    result=dict(schema=SCHEMA,adapter_version=ADAPTER_VERSION,project_id=project_id,
        registration_digest=_digest(["safe-check-registration/1",project_id,scope_token,runtime_manifest._store_identity(conn)]),
        repository_identity_digest=_digest(["safe-check-repository/1",*identity]),
        **rev,detection_digest=detection["detection_digest"],pack=pack,
        playbook_digest=entry["playbook_digest"],playbook_version=entry["playbook_version"],
        component_root=root,target=target,selection="explicit",source_declaration=dict(status=manifest_status,
            evidence=evidence,basis=("declared" if any(v["confidence"]=="declared" for v in evidence)
            else "presence" if evidence else "undetermined"),observed_component_stacks=observed,incomplete_manifest_scan=incomplete),
        prerequisites=tools,checks=checks,review_required=True,installed_sdk_verified=False,
        runtime_verified=False,release_ready=False,execution_authorized=False,activation_performed=False)
    result["plan_digest"]=_digest(result)
    return result


def cli_parser():
    """Every plan requires an exact scope and target. No execution action exists."""
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self,message):
            # Never echo unexpected command-line values; a user may paste a
            # registration token into an unsupported flag by mistake.
            self.exit(2,"Invalid safe check command. Use --help. Registration token is prompted.\n")
    p=Parser(prog="python3 -m agenthq.safe_check_catalog",allow_abbrev=False,
             description="Plan reviewed checks from existing committed source; never execute them",
             epilog="Use 'python3 -m agenthq.safe_check_catalog catalog' for public curated metadata without opening a workspace.")
    p.add_argument("--db",required=True,help="Existing local workspace SQLite file (absolute path)")
    p.add_argument("--project",required=True,type=int,help="Exact registered project ID")
    p.add_argument("--commit",required=True,help="Full reviewed Git commit SHA")
    p.add_argument("--pack",required=True,choices=sorted(TARGETS))
    p.add_argument("--target",required=True,choices=sorted({target for targets in TARGETS.values() for target in targets}))
    p.add_argument("--component",required=True,help="Explicit repository-relative root or .")
    p.add_argument("--probe-local-tools",action="store_true",help="Optional PATH presence only; no executable is run")
    return p


def main(argv=None):
    from contextlib import closing
    import getpass
    import json
    import sqlite3
    import sys
    # Reuse the already tested owner-local SQLite/no-echo terminal boundary.
    # This is not team authentication: an exact local registration token is
    # required and the operator must control the workspace filesystem.
    from .team_cli import _open,_secret
    argv=sys.argv[1:] if argv is None else argv
    if argv==["catalog"]:
        # Public immutable metadata. No DB selection or credential prompt.
        print(json.dumps(dict(schema=SCHEMA,adapter_version=ADAPTER_VERSION,
                              playbooks=catalog(),execution_authorized=False),ensure_ascii=True,indent=2,allow_nan=False))
        return 0
    args=cli_parser().parse_args(argv)
    try:
        _need(1<=args.project<2**63,"invalid project")
        _need(args.target in TARGETS[args.pack],"explicit supported target required")
        _component(args.component)
        git._id(args.commit)
        token=_secret("Project registration token: ")
        with closing(_open(args.db,False)) as conn:
            conn.execute("PRAGMA query_only=ON")
            result=plan(conn,args.project,token,args.commit,pack=args.pack,target=args.target,
                        component_root=args.component,probe_local_tools=args.probe_local_tools)
        # Even a tracked source directory with a coincidentally identical name
        # must not result in disclosure of the supplied bearer.
        encoded=json.dumps(result,ensure_ascii=True,indent=2,allow_nan=False)
        _need(token not in encoded,"private registration material in plan")
        print(encoded)
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("Safe check plan refused. Check the owner-local workspace, scope, commit and target.",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
