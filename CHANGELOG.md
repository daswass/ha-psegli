# Changelog

## 2.4.25 automation app (app only)

- Package the merged My Account form fix (#46) so Supervisor offers an explicit upgrade. Recognize the ordinary password field without treating it as OTP; retain the existing stops for MFA and CAPTCHA.
- The integration stays at 2.4.26. This release does not change statistics parsing or establish unattended recovery.

## 2.4.26 integration / 2.4.24 automation app (candidate)

- Replace the conflated human-action boolean with an atomic, finite document decision. Explicit OTP/factor/CAPTCHA markers stop as human action; authentication-error structure stops separately; generic alerts and unknown/ambiguous states stop without falsely claiming MFA is required. Fixed categories survive both packaged sanitizers and HA receipts.
- Require unique enabled login controls and fresh classification before the existing sole credential action. Preserve challenge stops, durable gate/cooldown, zero-retry guarded transport, verified authoritative snapshot handoff and HA import milestones.
- No provider evidence establishes a safe informational-alert identity allow-rule. Therefore informational-looking identity alerts remain stopped: this release corrects classification and ambiguity safety, not the unknown live cause or a proven live restoration. No new live login/MFA cycle is justified merely to collect categories. See [decision limits and acceptance](docs/recovery-decision.md).

## 2.4.25 integration / 2.4.23 automation app (candidate)

- Introduce a shared recovery transaction observation/finalization boundary: bounded allowlisted bootstrap settling, document-bound credential controls, one durable credential permission, and separate protected/persisted/HA-accepted/import-committed milestones. Unknown errors and provider challenges still stop; no credential retries or gate-policy loosening.
- Manual and automatic finalization capture post-verification cookies/storage before handoff. HA independently validates the hourly data path; data/transport failures do not initiate another login. Preserve all TOU/flat parser fixes and IDs.
- Add opt-in localhost real-Chromium tests invoking the production Python controller, verifier, snapshot capture and HA HTTP client/parser, plus cancellation, navigation replacement and state handoff regressions. No live authentication/restoration/deployment is claimed. See [transaction contract and acceptance](docs/recovery-transaction.md).

## 2.4.24 (integration only)

- Fix the flat-format guard rejecting TOU chart envelopes containing explicitly empty base-meter legend/identity markers. Such markers contain no competing readings and remain available to the existing TOU identity validator.
- Preserve fail-closed rejection when flat and TOU channels both carry data, including zero-only readings; missing/null/malformed data is not considered an empty marker. Do not prefer a populated total over a breakdown or discard either silently.
- Integration only; automation app remains 2.4.22. No authentication, statistic-ID, recorder-history, Energy-preference or automatic-backfill changes. Synthetic full-envelope regressions reproduce the prior refusal; real-account payload diagnosis and live acceptance remain separate.

## 2.4.23 integration / 2.4.22 automation app (candidate, diagnostic only)

- Distinguish fixed precredential browser substages and timeout/navigation/page-closed/locator-ambiguity/inspection error categories without retaining or exporting raw exceptions. Authentication, stop boundaries, request counts and persistent gate behavior are unchanged; no retry or rearm is added.
- Update identical evidence contracts in both separately packaged components. The integration therefore advances beyond already-merged 2.4.22 (#39); this is not an app-only release. Preserve #39 flat-rate support and all TOU statistic IDs/data.
- Localhost cached-Chromium fixtures and actual primary-flow/ASGI/HA-helper regressions are diagnostic evidence, not a reproduction or repair of the historical live failure. See [precredential investigation](docs/precredential-navigation.md). No deployment, live authentication or restoration claim.

## 2.4.22 (integration only)

- Recognize the narrow flat-rate (180) signed grid column-pair format before indexing by display name, preserving both channels instead of overwriting one. Require exact meter/empty-g-marker identity, explicit kWh, aligned hourly coverage and unambiguous signs.
- Add separate external statistics psegli:flat_usage and psegli:flat_export; preserve all four existing TOU IDs. No Energy configuration changes, migration, automatic backfill, authentication changes or automation-app version bump (app stays 2.4.21).
- Fail closed on unknown/overlapping representations, missing readings, single mixed-sign net channels and ambiguous zero-only pairs. Synthetic offline regressions only; reporter/live acceptance remains outstanding. See [flat-rate acceptance](docs/energy-statistics.md#flat-rate-grid-channels-in-2422).

## 2.4.21 (integration and automation app)

- Package the already-merged PR #37 bounded recovery/manual-rearm diagnostics as an explicit release. No authentication behavior or safety limit changes.
- Both manifests advance to 2.4.21 so deployment does not rely on silently replacing same-version files. Installed 2.4.20 app / 2.4.18 integration are unchanged until a separately authorized deployment.
- A successful manual import is not proof of gate rearm or aged recovery; see [diagnostic evidence and acceptance](docs/recovery-evidence.md).

## 2.4.20 (automation app only)

- Fix manual login's cached-IdP/account-redirect race: classify only the freshly settled exact origin, and let a real account landing continue into energy-session capture.
- Replace broad HTML MFA keywords and substring Email/phone links with visible exact-label authentication controls. Never act on account/untrusted origins; stop unknown/CAPTCHA UI and uncertain effects without credential/code retries. Preserve at most one code-send attempt and the existing pending-challenge flow.
- Add actual-method offline DOM/wire regressions for the reported footer-contact click, genuine MFA, navigation boundaries, unknown/challenged pages, and secretless errors. App version only; integration remains 2.4.18. No deployment or further provider authentication is included. See [evidence and limits](docs/primary-recovery.md#2420-manual-mfa-origin-correction).

## 2.4.18 (unreleased; integration and automation app)

- Restore a functional, explicitly opted-in primary credential recovery fallback after HTTP/saved-identity rejection, using a separate noninteractive endpoint rather than the interactive MFA login.
- One ordinary primary credential submission at most; no factor selection, Send/Resend, code submission, CAPTCHA solving or new stealth behavior. Preserve account-scoped private identity and stable user agent.
- Persist a secretless account-specific failure breaker before browser work. Failure, challenge, timeout, cancellation and uncertain effects remain blocked across polls/restarts; verified success rearms with 30-minute cooldown. Explicit protected-data-verified manual authentication can rearm.
- Require fresh protected numeric ChartData before automatic session persistence/success; retain independent HA validation and serialized scoped-cookie transactions. No energy parser, statistic ID, recorder history or automatic backfill changes.
- Opt-in defaults off. Configure saves policy without login; explicit refresh_session performs manual sign-in. Both components must be upgraded after review/merge. See [recovery contract and acceptance checks](docs/primary-recovery.md).
- Offline-tested implementation, not a demonstrated production restoration or diagnosis of the observed ~37-minute expiry. Provider policy can still require human verification.

## 2.4.17 (unreleased; integration only)

- Use the standard requests/cookiejar parser to reconcile bootstrap cookies by the response's actual domain and path, including deletion records. A Set-Cookie without Path on /Dashboard/Chart is scoped to /Dashboard, not /. Preserve same-name root seeds until a root-scoped rotation or deletion replaces them.
- Coordinate imports, scheduled connection checks, explicit refresh/MFA completion, options updates, setup, unload and private session persistence under one task-owned transaction lock. Reuse the existing client; roll back failed/cancelled renewal candidates and reject stale browser results after a newer options cookie arrives.
- Drain cancelled HTTP executor work before releasing session ownership, without blocking Home Assistant's event loop or starting additional requests. Keep existing recorder-import serialization.
- Add offline regressions using real requests preparation/response hooks and deterministic executor barriers. No provider authentication, MFA, browser automation, retry policy, schedule, service schema or HA configuration changes.
- These are confirmed correctness fixes, **not a demonstrated fix for the observed approximately 37-minute authentication failure**. Persistent authentication's root cause remains unproven. No live authentication or deployment was performed.
- Integration version 2.4.17 avoids existing release tags v2.4.15 and v2.4.16; the automation app stays 2.4.16. After review and merge, release/tag v2.4.17 for HACS and update the integration only. Do not deploy or backfill as part of this PR.

## 2.4.14

- Automation app 2.4.14: replace post-login/MFA network-idle requirements with bounded verification of the exact energy dashboard, a nonempty verification token, and its session cookie. Continuing background traffic must not invalidate a ready session (issue #17).
- Distinguish incomplete verification from a later dashboard failure; bound browser cleanup on success, failure, and cancellation. Offline regressions cover the reported failure mode; reporter confirmation is still required. Update the automation app image to activate this fix; integration code/version is unchanged by it.
- Accept independently bounded, later-starting export channels in paired hourly charts. Preserve all measured imports and only observed export coverage; never invent zero exports before coverage begins.
- Validate each direction's hourly continuity and inactive tariff evidence independently. Ambiguous zero-only unequal channels, internal gaps, duplicates, non-finite data and DST ambiguity still fail closed.
- Show a useful Home Assistant service error for rejected chart/window data instead of an unknown error. Earlier committed windows remain committed when a later window fails.
- Historical repair requires an explicit rerun after installation; this release does not automatically backfill.

## 2.4.13

- Add a local saved-session inspection endpoint returning allowlisted cookie metadata and storage counts only. No cookie/storage values, arbitrary names, provider URLs, or page contents are returned.
- Failed saved-session reuse now reports fixed navigation stage/location categories and exception class. Navigation and authentication behavior are unchanged; this is diagnosis, not a claimed session-retention fix.
- SessionStorage and IndexedDB requirements remain unproven. No additional login, verification request, or provider security bypass is introduced.
- Includes the merged PR26 paired-hourly-column parser correction. Update integration and app together after merge to enable diagnostics.

## 2.4.12 (unreleased; integration only)

- Consolidate the useful parts of contributor PRs #18, #19, and #20 without reverting 2.4.11 authentication safeguards.
- Preserve recorder mean/unit metadata and older-Core fallback; require a nonempty Dashboard verification token.
- Add separate gross export statistics, explicit 28-day fetch windows, exports-only backfills, committed serialized imports, and date-specific New York timestamps.
- Reconcile later cumulative rows immediately after historical corrections; reject missing recorded hours, null readings, out-of-window responses, and ambiguous/nonexistent DST labels rather than guessing.
- No app/browser source changes or deployment in this PR. The app remains 2.4.11; a future integration release/tag v2.4.12 must be made only after review/merge.

## 2.4.11

- Add optional fresh and restart fields to the manual psegli.refresh_cookie service. Fresh starts without loading local saved browser identity; it does not delete saved state or bypass provider credentials/MFA. Pending verification stays intact unless restart is explicitly requested.
- Mitigate a possible post-submit navigation race by retrying document reads only (at most three reads). Never retry credential submission or code delivery. The cause of the observed login failure remains unproven.
- Log only fixed browser failure stage and exception class, never exception text, URLs, page contents, credentials, or verification codes.
- Update BOTH integration and app after merging; release/tag v2.4.11. No unattended credential login behavior changes.

## 2.4.10

- Renew expired MyMeter sessions through a dedicated saved-browser-only endpoint.
- Never enter credentials, request codes, or replace pending MFA during renewal.
- Bound and serialize renewal attempts; preserve manual authentication fallback.
- Dismiss authentication warnings after verified renewal and import fresh data.
- Replace tracked infinite background loop with native HA timer registration.

Update BOTH integration and app after merging; release/tag v2.4.10 for HACS,
refresh the Supervisor store, and update the app image. No automatic new login
is permitted. Verify saved-state-only reuse on the live provider after deployment.

## 2.4.9

- Stop unattended login/MFA on startup and half-hour updates; retain manual recovery.
- Keep pending verification idempotent and serialize browser authentication.
- Retain validated Playwright identity privately and try saved SSO before credentials.
- Honor rotated/deleted scoped cookies and preserve validated session state on restart.
- Apply options cookies to the running client; cancel per-entry background tasks.
- Preserve measured chart series and declare recorder energy unit metadata.
- Remove authentication secrets from diagnostics.

### Release / deployment

After merging, create GitHub release/tag v2.4.9 for HACS. Both the integration
manifest and Supervisor app metadata use 2.4.9. Refresh the Supervisor app store
and update the PSEG app: its Dockerfile builds/copies the versioned source, so an
integration-only update cannot activate browser-state persistence. Update both
components, then restart Core once for the Python code. Keep /data private.

One explicit login/MFA may be needed to establish retained browser state. Verify
saved-session reuse across an app restart before claiming end-to-end persistence.
PSEG may still require MFA; no OAuth refresh-token exchange is implemented.
