# ADR: Rust as an optional worker runtime

Status: PROPOSED — no production change in P0.

Agent HQ v0.6.0 is a tested local Python/SQLite control plane. P0 preserves its public CLI,
database migrations, evidence contracts, and no-account installation. Rust is a promising
implementation language for a future long-lived remote/isolated worker daemon, rather than
an automatic justification to rewrite tested orchestration, reports or dashboard code.

## Proposed boundary (P1/P2)
- Control plane sends a typed, versioned job and lease; runner reports normalized events,
  actual worker/process identity, timestamps and proof artifact digests.
- Worker may initially use the existing Python adapter; a Rust worker binary is optional
  and speaks the same interface. Provider credentials remain under the user's configured
  runtime, not copied into HQ state.
- Start, observe, checkpoint, cancel, expiry, retry and hard process limits must have
  independent integration tests. A Git worktree is not a security sandbox.
- Native Rust process wrappers do not imply safe cancellation automatically; explicit
  process group cleanup and sandbox boundary tests are required. See
  [Tokio process](https://docs.rs/tokio/latest/tokio/process/struct.Command.html).
- No unverified remote worker or runtime is advertised as working.

## Go / no-go
1. Measure existing local runner: peak RSS, CPU, events/sec, cancellation latency and
   checkpoint/recovery latency on the same synthetic six-slot workload.
2. Establish Rust toolchain/version, lock dependencies and verify builds on macOS and Linux
   (no silent installer; currently rustc/cargo are not observed on PATH on the development Mac).
3. Compare equivalent implementations on the same tasks and test compatibility; do not measure
   model response time as worker performance.
4. Adopt only if it improves a relevant bottleneck or makes deployment materially simpler;
   maintain the Python fallback, avoid a second database or duplicated task semantics.
5. The prototype is separate from the P0 release gate. No migration of existing local data.
