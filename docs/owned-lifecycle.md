# Owned lifecycle boundary (distribution-native-lifecycle draft)

A lease, stored attempt, checkpoint, PID, stdout text, or heartbeat is not
proof that a worker stopped. The runner records a durable opaque launch
intent before spawning. A failed Popen before a handle is returned may record
a known-no-child refusal. Successful spawn and confirmed direct-child exit
remain separate observations. No PID is persisted or used for later adoption.

Known cleanup uncertainty and **any** prior observed start or unresolved
launch intent without a confirmed end fence new claims/requeues, even after
lease expiry. Expiry is a lease fact, not an exit receipt. Ordinary expired
leases without observed launches remain recoverable. End timestamps require
an actual integer exit code. No operator reconciliation or prior child exit
is fabricated here. No automatic clearing of uncertainty is provided.

Generic natural direct-child exit plus fully drained stdout/EOF records
`direct_child_eof`, not a claim that detached descendants stopped. Timeout,
cancel, overflow or unconfirmed output closure requires the authorized
owned-group path. Before the single hard stop signal the owner must still
hold its unreaped, newly spawned direct child identity (default SIGCHLD,
waitid WNOWAIT); no process listing, no alternate PID signal after denied
group action, and no numeric signal after reap. Denied/uncertain cleanup
does not seal or end the attempt; its retained checkpoint is not evidence of
acknowledged termination. Signed expiry retains its stricter hard owned-group
guarantee and may fail closed where OS authority is unavailable.

## Built-in offline fixture only

The Mission Demo writes a fixed locally reviewed synthetic worker in a fresh
private fixture root. It cannot authorize ordinary user projects or provider
execution. Two inherited private pipes carry a random nonce, exact child
HELLO (PID and interpreter path identity commitment), CANCEL and STOPPED/DONE
receipts. The original parent confirms the actual direct wait, exact exit
(75/0/0), control-channel EOF and real stdout EOF; only then records
`synthetic_cooperative`. No process signal or detached-child guarantee is
used by this reviewed no-descendant fixture. The old denied runtime is not
adopted or inspected.

The exact demo proof and Crash Lab fixtures use a separate private finite
authority from built-in trusted local code: no CLI/API flag or arbitrary
provider. Scope is validated against the known fresh DB/project/checkpoint
and fixed test contents, or exact generated manifest and known committed
snapshot bytes. All finite Git/Python commands record actual direct exit and
fully drained output (`finite_direct_eof`); timeout/cancel/cap failure stops
with uncertainty, no alternate signal permission and no green evidence.
Ordinary proof and Crash Lab natural direct-child EOF are similarly limited
observations; abnormal generic commands need confirmed owned-group stop.

This is not general provider cancellation in a deny-signal OS sandbox; it
does not authenticate downloaded runtimes, certify native app readiness, or
establish closure of every detached process.
