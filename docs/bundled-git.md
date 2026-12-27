# Bundled Git first-run boundary (distribution draft)

Ordinary source checkouts retain the existing Git behavior. A separately
reviewed app assembler may install an exact local Git runtime under
`runtime/git/`, adjacent to this source root. A packaged entrypoint **must**
call `agenthq.bundled_git.require_runtime()` before launching Git-dependent
code, in the same Python process. This refuses absence and latches the
requirement; it never recovers a failed package by silently using system Git.
Ordinary source does not call this gate.

The fixed `runtime/git-manifest.json` describes the exact inventoried vendor
tree: schema 1, kind `agenthq-bundled-git/1`, platform (`darwin` or `linux`),
architecture (`arm64` or `x86_64`), binary `bin/git`, exec_path
`libexec/git-core`, templates `share/git-core/templates`, directories (relative
path strings, root omitted), and files (regular entries with path, kind
`file`, size, four-digit octal mode, SHA-256; or explicit alias with path,
kind `symlink`, direct sibling regular executable target). No arbitrary
project/user-supplied path or environment override is accepted.

Owner/root-controlled canonical layout and non-group/world-writable real
directories are required. All declared files are bounded, verified regular
files without hardlinks/special modes; undeclared entries are denied. The
reviewed vendor's explicit direct sibling aliases in git-core are allowed,
not directory links, external paths, traversal or chains. The binary hash is
reobserved before selection; cached helper digests only reuse unchanged
process-local filesystem fingerprints (including ctime). This is local
integrity within the trusted owner/OS boundary, not vendor signature
authentication, a complete dynamic library audit, or protection against a
concurrently malicious same-UID owner.

Bundled invocation uses a minimal HOME/temp/locale environment with exact
bundle Git path, exec path and templates. Ambient loader/shell/proxy/credential
and Git configuration variables are not inherited; remote protocol is
disabled. Vendor system config is not enabled. Proof/Crash Lab retain their
bounded process, no-hooks, config and checkpoint guards. The first-run local
demo Git paths, runner Git operations and read-only recent project log are
adapted; workspace snapshot metadata uses the same verified Git path and
separate stdout. Other provider/runtime and tool paths are not a claim of
installer-wide independence from system tooling.

No bundled runtime is distributed by this source package. Synthetic fixture
tests demonstrate scope, integrity and fail-closed behavior only; actual
vendor runtime, assembled app, dynamic dependencies and clean OS matrix
require separately reviewed acceptance. No release/signature authorization
is implied.
