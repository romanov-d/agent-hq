#!/usr/bin/env python3
"""Build a separate local viewer outside Applications; no install/login changes."""
import argparse, ast, os, platform, plistlib, subprocess, tempfile, shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
def validate_port(value):
    if isinstance(value,bool): raise ValueError("Invalid Agent HQ port")
    if not isinstance(value,int):
        if not isinstance(value,str) or not value.isascii() or not value.isdecimal():
            raise ValueError("Invalid Agent HQ port")
        value=int(value)
    if not 1024 <= value <= 65535: raise ValueError("Port must be between 1024 and 65535")
    return value

def repo_default_port():
    # Read the public checkout's server default, not any private or ambient user config.
    path=HERE.parents[1]/"agenthq/server.py"
    tree=ast.parse(path.read_text(encoding="utf-8"))
    for item in tree.body:
        if not isinstance(item,ast.Assign) or not any(isinstance(t,ast.Name) and t.id=="PORT" for t in item.targets): continue
        try:
            inner=item.value.args[0]
            if (isinstance(item.value.func,ast.Name) and item.value.func.id=="int"
                    and isinstance(inner.func,ast.Attribute) and inner.func.attr=="get"
                    and isinstance(inner.func.value,ast.Attribute) and inner.func.value.attr=="environ"
                    and isinstance(inner.func.value.value,ast.Name) and inner.func.value.value.id=="os"
                    and ast.literal_eval(inner.args[0])=="AGENTHQ_PORT"):
                return validate_port(ast.literal_eval(inner.args[1]))
        except (AttributeError,IndexError,ValueError,TypeError):
            break
    raise ValueError("Repository's default port could not be read; set --port explicitly")

def bundle_info(default_port, smoke=False):
    return dict(CFBundleName="Agent HQ", CFBundleDisplayName="Agent HQ", CFBundleExecutable="AgentHQWindow",
        CFBundleIdentifier="solutions.atoms.agenthq.nativeviewer" + (".smoke" if smoke else ""),
        HQDefaultPort=validate_port(default_port), CFBundleIconFile="AppIcon", CFBundlePackageType="APPL", CFBundleVersion="1", CFBundleShortVersionString="1.0",
        NSHighResolutionCapable=True, LSMinimumSystemVersion="12.0",
        NSAppTransportSecurity={"NSAllowsLocalNetworking":True})

def login_job(app):
    binary = app.absolute()/"Contents"/"MacOS"/"AgentHQWindow"
    return dict(Label="solutions.atoms.agenthq.nativeviewer", ProgramArguments=[str(binary)],
        RunAtLoad=True, KeepAlive={"SuccessfulExit":False}, ThrottleInterval=15, LimitLoadToSessionType="Aqua")

def build(app, icon, default_port=None, *, smoke=False):
    default_port=repo_default_port() if default_port is None else validate_port(default_port)
    if platform.system() != "Darwin":
        raise RuntimeError("Building the window requires macOS and Xcode command line tools")
    if app.exists() or app.suffix != ".app" or "Applications" in app.resolve().parts:
        raise ValueError("Choose a NEW staging .app outside Applications; this builder never replaces installed apps")
    if not icon.is_file(): raise ValueError("Pass the reviewed Agent HQ PNG or ICNS icon")
    macos = app/"Contents"/"MacOS"; res = app/"Contents"/"Resources"
    macos.mkdir(parents=True, exist_ok=False); res.mkdir()
    info = bundle_info(default_port,smoke)
    with (app/"Contents"/"Info.plist").open("xb") as f: plistlib.dump(info, f)
    if icon.suffix.lower() == ".icns": shutil.copy2(icon,res/"AppIcon.icns")
    else:
        with tempfile.TemporaryDirectory() as d:
            iconset = Path(d)/"AppIcon.iconset"; iconset.mkdir()
            for size in (16,32,128,256,512):
                for scale in (1,2):
                    out = iconset/("icon_%dx%d%s.png" % (size,size,"@2x" if scale==2 else ""))
                    subprocess.run(["sips","-s","format","png","-z",str(size*scale),str(size*scale),str(icon),
                        "--out",str(out)], check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["iconutil","-c","icns",str(iconset),"-o",str(res/"AppIcon.icns")],check=True)
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET="12.0")
    subprocess.run(["xcrun","swiftc","-swift-version","5","-O","-framework","AppKit","-framework","WebKit",
        *(["-D","HQ_NATIVE_SMOKE"] if smoke else []),str(HERE/"Window.swift"),"-o",str(macos/"AgentHQWindow")],
        check=True, env=env)
    # Ad-hoc signing is local only; no Developer ID credentials or fees.
    subprocess.run(["codesign","--force","--sign","-",str(app)],check=True)
    subprocess.run(["codesign","--verify","--deep","--strict",str(app)],check=True)
    return app

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("app", type=Path)
    p.add_argument("--port", type=validate_port, help="override the default from the source checkout")
    p.add_argument("--icon", type=Path, default=HERE.parent/"icon.png")
    p.add_argument("--write-login-template", type=Path, help="write only, no registration; uses this app path")
    args=p.parse_args(); build(args.app,args.icon,args.port)
    if args.write_login_template:
        if "LaunchAgents" in args.write_login_template.resolve().parts:
            p.error("Export the template to staging, not to LaunchAgents")
        with args.write_login_template.open("xb") as f: plistlib.dump(login_job(args.app),f)
    print(args.app)
