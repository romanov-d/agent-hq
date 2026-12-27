# Know what stopped

Mission control refreshes every five seconds while visible. A lease is a time-limited permission to write, **not** evidence that a worker is alive. A recent observation means the local runner spawned its own child or recently checked it. It is not a continuous guarantee. An old heartbeat (>6 s) means **unknown**: the runner could be suspended, disconnected, or dead. A manual claim has no child observation. A recorded exit or signal is a separate, observed event; neither clean exit nor a checkpoint means verified.

From the registered repository:

```sh
agent-hq mission inspect 1
agent-hq mission cancel 1 --attempt 2  # ask this attempt's owner to stop
agent-hq mission handoff 1 --attempt 2 > run-2.json
agent-hq mission requeue 1 --attempt 2 # after interruption/failure; refuses stale attempt IDs
```

Replace the task and attempt IDs with those in the inspector. Cancellation is a local SQLite request, **not** a system kill. Only the runner holding the original child object can honor it. A paused or dead runner cannot acknowledge a request. Wait for recorded interruption or lease expiry before requeuing; old claims are fenced. A redacted JSON handoff can also be downloaded from the selected task. It contains IDs, observations, event timestamps, checkpoint commits and verification summaries, not prompts, check argv, worktree paths, session tokens or transcripts. The public run handle is an observation label, not a credential.

A subsequent authorized worker starts in a separate worktree from the last recorded Git checkpoint. An uncommitted file the runner never sealed cannot be recovered from a handoff. An independently recorded passing check must point to the exact SHA. Nothing here automatically publishes, reruns, or verifies a task.

No runtime migration to Rust was required for this feature: a bounded local observation per second, SQLite and an opaque child handle are sufficient.
