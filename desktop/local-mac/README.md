# Optional macOS native viewer

A source-built AppKit + WebKit window for the local Agent HQ dashboard. This
is a thin frontend to the same loopback server and workspace database, not
another backend or a separate workspace. Closing the window does not stop
the server.

## Requirements

- macOS 12 or later (minimum deployment target, not a tested version matrix).
- Xcode or the Xcode command line tools with Swift, macOS SDK, sips and iconutil.
- A supported Python installation for the source checkout and an already
  running Agent HQ service. No API key or Apple Developer account is needed
  to build this local preview.
- The build is host-architecture-specific. Tested here on Apple silicon;
  Intel and older macOS releases still need their own verification.

## From a reviewed source checkout

Use two terminals, one for the local server, one for the window. In the first:

    python3 -I bin/agent-hq ui --no-open

In the second, run the viewer builder:

    python3 desktop/local-mac/build.py './dist/Agent HQ Native.app'
    open './dist/Agent HQ Native.app'

The build uses the CLI's default port from the source checkout's server.py.
The app only connects to 127.0.0.1 and validates /api/health before navigating
to the dashboard. It does not open a second server or touch database files.

Use a new output directory if the bundle already exists. The builder never
overwrites an installed application or changes login settings. A local
ad-hoc bundle is created and verified; it is not Developer ID signed or
Apple notarized. Do not change macOS security settings to install it.

### Custom port

Start the backend on your chosen unused loopback port:

    python3 -I bin/agent-hq ui --port 8123 --no-open

Choose the same port when building:

    python3 desktop/local-mac/build.py './dist/Agent HQ Alternate.app' --port 8123

Alternatively, configure a previously built viewer with the macOS preferences
domain before opening it from Finder (quit any currently running viewer first):

    defaults write solutions.atoms.agenthq.nativeviewer HQPort -int 8123

To restore its build-time default:

    defaults delete solutions.atoms.agenthq.nativeviewer HQPort

The viewer also accepts a valid AGENTHQ_PORT in the launching process environment.
An explicit environment setting takes priority over the preference and then the
build default. Invalid values stop the app rather than falling back to another
port. The service must be on loopback; a remote URL is not supported.

## Behavior and limitations

- Standard resizable native window and Dock icon. The dashboard supplies its
  existing HTML/JS UI. No external website is used for the interface.
- Connection and initial load retry, an indicator for service interruptions,
  WebKit content-process recovery, normal editing shortcuts, file selection,
  and user-chosen download destinations. Native UI delegates do not auto-open
  external URLs; an explicit HTTP(S) link click requires confirmation.
- The default webview data store has its own UI preferences; browser bookmarks
  and settings are not automatically imported.
- The server's health contract recognizes the service protocol, not the identity
  of all software running under the same OS user. Use a reviewed checkout.
- The native viewer does not manage login items, launch or restart the backend.
  Keep any independently supervised backend on its own service. For advanced
  users, the builder can emit a separate optional GUI launchd plist template
  with --write-login-template <new staging path>. It is never registered by
  the builder and must be reviewed against the final bundle path. No second
  backend job should be created.
- The existing desktop controller and source CLI remain supported independent
  entry points. This native viewer is a new optional source preview, not a
  replacement public disk image, Windows installer or automatic installation.

## Verification

    python3 desktop/local-mac/test_window.py

The smoke builds an isolated test bundle, starts a loopback fixture on an
OS-assigned port, opens the test bundle via LaunchServices (the same mechanism
used by Finder), rejects an unrelated service response and proves an actual
WebKit page executed fixture JavaScript. No working database, backend listener,
user login item, account or model key is used. Linux/Windows run the contract
checks while the macOS window smoke is skipped.

A passing local Apple-silicon test does not certify the hosted desktop CI,
all platforms, public signing/notarization or production readiness.
