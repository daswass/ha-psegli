# Recovery evidence: diagnostic correction, not restoration

For the later diagnostic-only precredential navigation investigation and
candidate version plan, see [precredential navigation](precredential-navigation.md).
The historical exception remains unknown; no authentication retry is added.

The diagnostic change merged as PR #37 at ca6393a. Release 2.4.21 packages
those merged changes for both the integration and app without altering behavior.
It does **not** establish
that renewal is restored, reset a gate, authorize a login, or change the deployed
app 2.4.20 / integration 2.4.18 until release review and authorized deployment.
The inspected installation has no HACS entry, so same-version HACS redownload
is unavailable there. The integration remains a documented manually copied custom
integration; do not silently replace its same-version files. Use the reviewed
versioned release, back up first, verify exact installed hashes and loaded
diagnostic imports, and restart Core only when required to load changed code.
The release preflight used read-only HA/SSH inspection and restored maintenance
SSH to stopped. No provider request, authentication, recorder import, deployment
or Core restart was performed to prepare this release.

## High-confidence code behavior

- Explicit manual login captures dashboard cookies independently of
  `rearm_after_manual`. Its existing additional protected-data check may return
  false while the login API still returns cookies. Previously that false result
  was silent. An exception only produced a generic warning.
- The HA flow validates the candidate using its own client; the manual refresh
  service can validate and invoke statistics import without knowing whether the
  app recovery gate was rearmed. A successful HA validation/import therefore
  does **not** imply automatic recovery permission. This behavior is preserved,
  not relaxed or made stricter by this diagnostic correction.
- App protected verification currently makes one GET of
  `/Dashboard/ChartData` with the default chart context. The integration uses
  GET too, after its own dashboard/token fetch and POST to `/Dashboard/Chart`
  to configure hourly granularity and the date range. That setup difference
  is visible in source; it is **not a proven cause of a live failure**. This
  change does not align the requests or add a diagnostic probe.
- The cause of the supplied approximately 21:00 live rejection remains unknown;
  the historical gate state was not independently read. It could not be
  reconstructed from the old missing/discarded evidence. Offline fixtures cannot establish provider state,
  request responses, current valid credentials or live long-term renewal.

## Evidence contract

App resume/recover responses and manual rearm results have fixed `event`,
`reason`, `stage` and `outcome` categories, server-generated UTC
`server_time_utc` and a new random UUIDv4 `correlation_id` per event.
The ID is ephemeral and is not derived from an account or persisted in gate
storage. The same metadata is preserved in the corresponding HA helper log.
Manual rearm evidence is included even when the cookie response is successful;
HA logs it before returning cookies to the unchanged config/service caller.
No new endpoint or persistent status store is introduced.

Only explicitly enumerated strings, exact booleans and exact integer click
counts 0/1 cross the evidence boundary. UTC and UUID fields have strict syntax
validation. Each boundary rebuilds an allowlisted dictionary; unknown keys,
unknown enum values, nested objects, boolean/integer confusion, exception names
and messages are not forwarded. Cookies, tokens, usernames, OTPs, URLs, headers,
response bodies, DOM text and meter readings are never evidence fields. App and
HA have identical copies of the small contract because they ship independently;
a regression checks byte parity. Legacy/malformed responses and transport
failures log fixed local categories without inventing server time or an ID.
Existing cookie response payloads are still private authentication material and
are **not** suitable for public logs or issue attachments.

### Interpretation

- `authentication_busy` / `verification_pending`: skipped before browser work.
- `gate_blocked`: existing reserve denied before constructing the browser. It
  intentionally does not distinguish manual-required, cooldown, unreadable or
  invalid gate storage, or failed reservation write. No extra disk read occurs.
- `saved_session_rejected` / `recovery_stopped`: operation did not meet its
  existing success requirements; the fixed stage records the last known step.
- `timeout` / `operation_error`: uncertain operation, not proof of bad credentials.
- Manual `protected_status` / `protected_untrusted` / `protected_json` /
  `protected_schema`: the unchanged protected check returned false; rearm denied.
  `protected_transport` is unknown, not evidence of a provider rejection.
- `gate_write_failed` at `gate_write`: protected verification passed but gate
  persistence raised. Outcome is unknown: atomic replacement may precede a
  durability error. This is distinct from protected-data denial; do not infer
  that a manual login failed or that a durable gate is ready.
- Manual `verified` means protected verification and the existing gate write
  returned successfully. The existing 30-minute cooldown still applies. Resume
  `verified` describes saved-session validation only, not a gate rearm.

There are no retries or extra protected requests. Selectors, credentials, success
criteria, gate/cooldown writes, opt-in policy, auth locking, timeouts and
MFA/code-delivery behavior are unchanged. Cancellation still propagates.
Authentication and cleanup control flow is retained.

## Offline evidence and limits

Use the existing interpreter; no dependency installation is required:

```sh
/private/tmp/ha-psegli-consolidation-venv/bin/python -m unittest discover -s tests -q
/private/tmp/ha-psegli-consolidation-venv/bin/python -m unittest discover -s tests -p test_recovery_evidence.py -q
```

The pre-change full baseline was 217 passing tests. Initial red regressions
showed no HA failure log, missing busy/pending diagnostics, silent false manual
rearm and no distinction for verified gate-write failure. The final suite also
covers actual FastAPI ASGI routing/JSON serialization through the real HA HTTP
helpers, failed resume/recovery, timeouts, hostile diagnostics, exact-type
redaction, correlation preservation, cancellation and unchanged cooldown.
The completed offline run passes 228 tests (217 existing plus 11 new).

The manual regression uses the real manual flow, dashboard readiness/capture,
private temporary state write and rearm with inert DOM/request doubles. It then
crosses actual API JSON and the HA refresh service, including validation and
import closure invocation, while the real temporary recovery gate stays blocked.
It does not mock a successful final browser result. Provider HTTP and recorder
writes are doubles; this is not an actual browser, provider login or HA import.
Existing actual-class recovery wire tests continue covering one credential click,
protected capture and persistent gate/cooldown semantics.

After independent review, any live acceptance still requires separate explicit
operator authorization and the checks in [primary recovery](primary-recovery.md).
Do not clear/override the gate, retry authentication or send a code to obtain
missing evidence. A future successful manual import alone remains insufficient
proof of automatic recovery or long-term session durability.
