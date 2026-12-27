# Local mobile status UI (P2 / #55 integration)

**Explicit local-only prototype.** The mobile service is separate from the legacy dashboard and existing read-only private owner API. It binds only `127.0.0.1`, requires TLS 1.2+, and refuses plaintext, alternate Host, proxy/forwarded headers, cross-origin requests, query/encoded paths and unknown routes. No public listener, forwarding, device-network setup, external QR service, provider access, or actual mobile deployment. Read-only by default. A separate explicit `--allow-actions` enables the [one-use owner handoff](mobile-scoped-actions.md) for local requeue, verified human review approval or cancellation. No process execution, remote listener or generic shell.

## Start a synthetic local instance

Use a previously provisioned private owner policy and an explicitly trusted local TLS certificate/key (same owner-only file requirements as `private_access` and `private_server`). Do not use production credentials or enable this listener publicly. Example for an isolated test policy:

```sh
python3 -m agenthq.mobile_http --auth-db /absolute/private/owner.sqlite \
  --cert /absolute/private/local-cert.pem --key /absolute/private/local-key.pem \
  --port 7791 --allow-mobile
```

This explicit process prints the two exact local routes, with no secrets:

- `https://127.0.0.1:7791/api/mobile/v1/owner/ui` — owner login and pairing/revocation.
- `https://127.0.0.1:7791/api/mobile/v1/device/ui` — one-project read-only mobile status.

Use a trusted certificate or an explicitly pinned **synthetic test** certificate. Never disable browser TLS validation globally. Stop the local process when finished. No automatic startup, system login item, service install, DNS, domain, tunnel or public endpoint is created.

## Flow and authority

1. Owner signs in with the private owner's existing one-time credential. The owner session is returned only in an independent host-only, Secure/HttpOnly/SameSite=Strict cookie. CSRF token is transient page memory; exact same-origin custom request header and CSRF are required for pairing/revocation/logout. Existing private-owner browser-cookie names are never accepted as mobile authority. The server derives owner and allowed projects from `private_access.Access`, not a submitted actor or scope token.
2. Select a granted project and click **Create one-time pairing**. The owner receives the expiring one-use pairing payload to copy/paste locally. It is not a browser cookie, provider token, redirection or publicly reachable QR URL. The form clears the payload on page-hide/visibility change, project switch, expiry, logout and offline. No external QR image generation or camera scanner in this slice. A fresh pairing invalidates earlier unused pairing code for that exact registration.
3. Paste the payload in the device page. The server redeems it and immediately exchanges the separate one-use device credential into a new local mobile read session. Both raw device credentials are discarded on the server after exchange, never returned as JSON or exposed to JS. The sole browser device session cookie is Secure/HttpOnly/SameSite=Strict, host-only and narrowly scoped to `/api/mobile/v1/device/`; the owner cookie is separate and scoped to `/api/mobile/v1/owner/`. **Cookies are not port-scoped**; these paths and different names minimize ambient exposure, not a same-host adversarial boundary. Use trusted same-host services only; do not run untrusted TLS services that can read or spoof these path cookies, and do not route this prototype through a shared local host. The owner/device contexts independently require their own credential and current policy. Session expiration requires re-pairing (no long-lived browser device token).
4. Device status is actual counts and durable job states, selected project only. Job and project identities are derived from the verified cookie, not request parameters. Refresh is manual or every 15 seconds while visible; hidden/offline/failed/revoked access clears rendered private state immediately or on the next failed check. No source, raw prompts, project file paths, secrets, raw traces, owner contacts, other projects or worker tokens. Device disconnect revokes its exact own session/device; owner can explicitly revoke all devices and pending codes for the selected project after confirmation. This is credential revocation, not a worker or process stop. Owner logout revokes the browser owner session, not independently paired mobile devices; revoke devices separately. Existing private owner signin/rotation semantics still apply (one active owner session).

## Static offline shell and access controls

Device manifest and SVG icon are static, with a service worker scoped to the device prefix. The worker explicitly caches exactly five immutable public shell assets (`ui`, CSS, JS, manifest, icon) fetched with credentials omitted, never any status/auth/pair/revoke/approval result, cookies, or private content. Owner UI is outside that cache/scope. HTTP always sends `Cache-Control: no-store`; this explicit service-worker exception contains static bytes only. No localStorage/sessionStorage persistence. The service worker does not intercept non-static requests. Offline/hidden pages clear private DOM; an offline reload may display the empty static shell with pairing disabled by absence of network, **never** private status or queued actions. The current static cache version is `agenthq-mobile-static-v2`; bump it when shell assets change and keep the exact allowlist. Site CSP denies external scripts/assets/framing/form submission, origin and custom-header checks deny cross-site POST, request body size and rates are bounded, TLS accept/read deadline and concurrency reuse existing private-server safeguards. No raw request/URL logging, no redirect, no general CORS, and no existing route fallback. This is not a hardened public/TLS ingress or multi-tenant device service.

## Reproduction and evidence

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_mobile_http.py -v
# Optional actual Chromium test; set the installed local Playwright module if needed.
AGENTHQ_TEST_MOBILE_UI=1 PLAYWRIGHT_MODULE=/absolute/path/to/playwright \
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_mobile_http.py -v
```

Optional `AGENTHQ_MOBILE_UI_SCREENS=/private/fixture/output` writes synthetic status screenshots (no QR, cookie, credential, owner identity or private fields). Browser test uses an ephemeral TLS certificate's exact SPKI pin, not a global ignore-certificate switch or system trust changes. Actual checks: authenticated owner pairing, one-use redemption, separate cookie attributes/paths and no JS-readable credential, owner CSRF/Host/Origin checks, scoped status, no legacy/public/action routes, device self-disconnect and owner project revoke, actual static-only Cache Storage allowlist, network-off reload with zero private status, revoke while offline then reconnect denied, fit at 320/390/768/1440, light/dark screenshots. The TLS and browser fixtures are isolated and contain synthetic data only. **Not verified:** installed PWA on iOS/Android, physical phone, camera/QR scanning, external TLS routing, mobile network, multi-tenant/public authentication, or signed remote action UI. Those require separate explicit implementation, threat review and tests.
