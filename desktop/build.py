"""Run from the root of a clean checkout."""
import platform
import subprocess
import sys
from pathlib import Path

mac = sys.platform == "darwin"
if not mac and sys.platform != "win32":
    sys.exit("Use macOS or Windows")
# Embed only public, allowlisted data. Windows has no openat/O_NOFOLLOW.
sys.path.insert(0, str(Path.cwd()))
from agenthq import dashboard_catalog as catalog, server
parts = [("agenthq", "dashboard.html"), ("plugin.json",), ("hooks", "codex-hooks.json"),
         catalog.HISTORICAL_REPORT, catalog.TOOLCHAIN_PINS, catalog.TOOLCHAIN_EVIDENCE]
parts.extend(("agenthq", "dashboard", filename) for filename, _ in server.DASHBOARD_ASSETS.values())
parts.extend(("skills", name, "SKILL.md") for name in catalog.SKILLS)
assets = {}
for key in parts:
    path = Path(*key)
    if path.resolve() != path.absolute() or not path.is_file():
        sys.exit(f"Expected regular file: {path}")
    assets[tuple(key)] = path.read_bytes()
Path("build").mkdir(exist_ok=True)
Path("build/hq_embedded.py").write_text("ASSETS = " + repr(assets), encoding="utf-8")
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
                "--name", "Agent HQ", "--icon", "desktop/icon.png", "--paths", ".",
                "--osx-bundle-identifier", "solutions.atoms.agenthq",
                "--paths", "build", "--hidden-import", "hq_embedded",
                "--add-data", "agenthq/schema.sql:agenthq", "--add-data", "agenthq/prices.json:agenthq",
                "--add-data", "LICENSE:.", "desktop/launch.py"], check=True)
# Claude invokes a console helper with piped stdin, independently of the GUI.
helper_dir = Path("dist/Agent HQ.app/Contents/MacOS" if mac else "dist/Agent HQ")
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
                "--console", "--name", "hq-claude-limits", "--distpath", str(helper_dir),
                "bin/claude-limits.py"], check=True)
if mac:
    app = Path("dist/Agent HQ.app")
    for key in ["CFBundleShortVersionString", "CFBundleVersion"]:
        subprocess.run(["plutil", "-replace", key, "-string", "0.8.0", app/"Contents/Info.plist"], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
    exe = app/"Contents/MacOS/Agent HQ"
else:
    exe = Path("dist/Agent HQ/Agent HQ.exe")
try:
    subprocess.run([exe.resolve(), "--smoke-test"], timeout=60, check=True)
except subprocess.CalledProcessError:
    if Path("desktop-error.log").exists():
        print(Path("desktop-error.log").read_text(encoding="utf-8"))
    raise
if mac:
    subprocess.run(["hdiutil", "create", "-ov", "-volname", "Agent HQ", "-srcfolder", app,
                    "-format", "UDZO", f"dist/Agent-HQ-macOS-{platform.machine()}.dmg"], check=True)
