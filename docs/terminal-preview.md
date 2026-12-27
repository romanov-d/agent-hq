# Local static preview (#32)

For an already registered repository, the owner can start a foreground preview of a selected commit from a local interactive terminal. No app scripts, builds, package installation, backend, provider or shell run. This is a deliberately inert static layout preview, not a general-purpose dev server, interactive terminal or remote desktop. It does not register a preview with, or expose it through, a dashboard or API.

From the Agent HQ checkout, replace every placeholder with the actual selected workspace database, registered project ID/token, commit, and explicitly reviewed relative files:

```sh
python3 -m agenthq.terminal_preview \
  --db /absolute/existing/workspace.sqlite \
  --project-id 42 --project-token <current-registration-token> \
  --commit <full-commit-sha> \
  --entry ui/index.html --file ui/index.html --file ui/style.css \
  --file ui/image.png --seconds 60 --allow-local-preview
```

The command requires a terminal on both stdin and stdout and explicit approval. These are local execution preconditions, **not** proof of human identity; never dispatch this command on behalf of untrusted requests. The workspace DB is opened read-only. The command prints the selected commit, provenance (source and served SHA256), and a random localhost-only preview URL. Open the URL manually in the browser. Ctrl-C closes the listener; otherwise it expires after the selected duration (1–120 seconds) or 128 accepted connections. No background service, browser auto-launch, install, database record, credentials, or raw terminal log.

The preview loads regular tracked blobs from the exact immutable commit (not dirty or untracked files), using the guarded artifact Git inspection. It allows one HTML entry and up to 23 explicitly declared CSS, raster-image and font files; relative asset paths must be exact declared paths, not absolute, encoded or traversing paths. HTML is parsed and re-serialized through a small tag/attribute allowlist; external links, refresh, scripts, embedded documents, form elements, SVG and undeclared assets are refused. No runtime JavaScript, dynamic application behavior or fidelity guarantee. Browsers receive a restrictive CSP, no-store, nosniff and no-referrer. The socket accepts only strict single-request GET/HEAD on IPv4 loopback and exact per-session URL paths; invalid Host is denied. Request size and time are capped, the project registration/root identity are checked again before serving, and changed DB identity or project scope closes the session. No proxy, uploads, arbitrary filesystem routes, cookies, auth headers, browser-provided commands or public server binding.

Only preview non-sensitive, owner-reviewed files. Path and recognizable credential-like text checks are conservative exclusions, not a complete secret scanner. CSS and assets are explicitly owner-selected trusted content; browser CSP is defense-in-depth, not an OS sandbox. The short-lived URL is a capability: keep it on the local workstation and do not share it. The feature is not designed for hostile code running under the same account or a compromised local browser.

## Checks

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_terminal_preview.py -v
```

An additional opt-in uses already installed Chromium and WebKit to check the actual committed page and stylesheet; no installation or external requests:

```sh
AGENTHQ_TEST_QA_BROWSER=1 PLAYWRIGHT_MODULE=/absolute/path/to/playwright \
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_terminal_preview.py -v
```

A real fixture verifies pinning against a dirty working tree, scope revocation, unsafe markup and asset denial, actual loopback paths/Host and header timeout, and browser rendering. Interactive editable PTY and remote session remain open under #32/#46; run logs remain deliberately recorded metadata only (workspace run-desk).

### Local project images

In Projects → Materials, choose Add image to attach a PNG or JPEG up to 12 MB.
Review the dimensions before saving. The browser redraws the image and stores
a PNG copy up to 1600 pixels per side and 600 KB. Keep the original separately.
Each registered project scope holds up to 20 distinct copies. Only View requests
the bytes. The local database and database backups contain the images, so keep
both private. Remove deletes the current copy and leaves older backups alone.
This action neither writes to the repository nor pins a file for an agent.
