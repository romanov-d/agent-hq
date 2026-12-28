"""Run from the root of a clean checkout."""
import platform
import subprocess
import sys
from pathlib import Path

mac = sys.platform == "darwin"
if not mac and sys.platform != "win32":
    sys.exit("Use macOS or Windows")
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
                "--name", "Agent HQ", "--icon", "desktop/icon.png", "--paths", ".",
                "--osx-bundle-identifier", "solutions.atoms.agenthq",
                "--add-data", "agenthq/dashboard:agenthq/dashboard",
                "--add-data", "agenthq/dashboard.html:agenthq",
                "--add-data", "agenthq/schema.sql:agenthq", "--add-data", "agenthq/prices.json:agenthq",
                "--add-data", "LICENSE:.", "desktop/launch.py"], check=True)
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
