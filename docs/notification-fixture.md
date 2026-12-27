# Durable synthetic webhook receipt check

The existing [notification outbox](notifications.md) remains explicitly opt-in and may send only to its fixed numeric-loopback test endpoint. A local receiving fixture is included to verify the handshake and durable duplicate handling; it cannot send messages to a service or real person.

For a disposable synthetic workspace, prepare a new private directory and a separate 32–128-byte random **binary fixture signing-key file**, both owner-only. Use a new dedicated receipt DB in that directory. This must not be an existing Agent HQ or third-party database. Set `PROJECT` to the synthetic sender's project ID, and use the same fixture signing key when explicitly reviewing the sender subscription.

```sh
python3 -m agenthq.notification_fixture --receipt-db "$RECEIPTS" --key-file "$KEY" \
    --project-id "$PROJECT" --port 0 --create-receipts --allow-synthetic-receiver
```

The command prints its exact local endpoint. It does not generate a sender subscription or enable one. Use the outbox's existing explicit review, enable and claim/delivery functions against that **fixture only**. Ctrl-C stops the fixture; to reopen its receipts use the same key/project and printed port, removing `--create-receipts`. It binds only 127.0.0.1, handles one bounded request at a time with a two-second receive deadline, rejects other paths/Host/transfer encoding/extra or repeated headers, checks the canonical event schema and authenticated body, and stores only stable ID, digest, source/event identity, event type and local acceptance time. No private event payload, signing key, request logs, receipt-body data or provider credentials are stored.

An exact same-key same-body retry returns the same acknowledgement even after receiver restart. Changing the canonical payload at the same key, or presenting a different key for an already accepted source event, is rejected. The fixture does not perform a downstream effect; a persisted row is a synthetic acceptance receipt, not proof of external notification or business execution. This store is dedicated strictly to one fixture project/key. Do not restore it over a live sender database or reuse a fixture across project registrations. Only use this with synthetic events and no forwarding or public tunnel.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_notification*.py' -v
```

The regression includes an actual committed receiver receipt with lost HTTP acknowledgement, a restarted receiver, explicit sender reconciliation and one matching durable receipt after retry. A real remote integration, recipient ownership, TLS egress authorization, external service idempotency, production deployment and external delivery remain **unverified**.
