# Bounded primary-account recovery (2.4.18)

The later [precredential investigation](precredential-navigation.md) adds only
finite failure evidence; it does not reproduce/repair the historical live
failure, retry credentials or rearm a blocked gate.

For the offline diagnostic-only correction to missing/discarded recovery and
manual rearm evidence, see [recovery evidence](recovery-evidence.md). It is not
a restoration claim, deployment, or authorization for another login attempt.

## Confirmed history, not an expiry diagnosis

9599072 called credential login when scheduled session validation failed. #22
(c5e3a13, 2.4.9) deliberately removed this fallback because interactive login
could select a factor and send another verification message at every rejection.
#23 (b0e5711) added saved-identity-only renewal. That path cannot authenticate when
both application and saved IdP sessions are rejected. This explains the missing
credential fallback, **not why a particular primary session expired after ~37
minutes**. Neither a bad primary password nor a universal MFA requirement has
been established.

## Activation and contract

Upgrade **both** integration and automation app to 2.4.18 after review/merge.
In PSEG Long Island Configure, explicitly enable allow_credential_recovery.
Existing installations remain saved-session-only by default. Saving this option
must not start login or send a code. Manual sign-in now requires checking
refresh_session explicitly (or calling refresh_cookie). Existing primary credentials are reused;
secondary/direct-verification profiles are neither read nor modified.

On scheduled connection rejection:

1. Keep scoped HTTP cookie rotation and ordinary validation first.
2. Try existing saved-only /session/resume.
3. Only when enabled, call separate /session/recover with primary credentials.
4. Atomically persist account-specific manual_required **before browser work**.
5. Load that account's private Playwright cookies/local storage into a normal
   browser with the existing stable user agent. Navigate the ordinary account
   login. At most one visible LOG IN click; observe completion of an IdP POST
   before accepting the account landing page. No arbitrary sleep decides success.
6. Stop at visible OTP/factor/CAPTCHA/error or any unknown/unfinished result.
   Never select a factor, click Send/Resend, submit a code, solve CAPTCHA, invoke
   provider callbacks, use stealth scripts, or retry a credential submission.
7. Require exact HTTPS energy dashboard, token, MM_SID and fresh protected
   ChartData containing numeric meter observations before saving state or
   reporting automatic success. HA independently validates the candidate under
   the existing serialized session transaction and rejects stale results.
8. Verified success rearms with durable 30-minute cooldown. Failure, timeout,
   cancellation, process death, corrupt/unreadable record or uncertain response
   stays blocked across polls/restarts. No timed retry after failed credentials.
   Explicit manual login plus fresh protected-data verification is the supported
   rearm path; changing options/host/password or restarting is not.

Private /data/recovery/<account-hash>.json holds only version, fixed state and
cooldown epoch (0600 in 0700 directory, atomic replace + fsync). No credentials,
cookies or account identifier. Do not delete it to "fix" a challenge. A missing
initial record permits one opted-in attempt. The global app auth lock prevents
overlapping manual/saved/direct/recovery browsers; HA session ownership preserves
cookie/history concurrency fixes.

PSEG may itself send a challenge as part of normal credential submission. We
cannot promise no provider-generated message or perpetual MFA-free access. This
code never initiates factor/code-delivery actions. Provider-required human
verification remains explicit manual work, not a background loop. No guessed
Remember Device control or fabricated trust/refresh token is added.

## 2.4.19 app readiness correction

The account login document may reach DOMContentLoaded before its JavaScript IdP
redirect. Recovery now observes only the exact HTTPS account `/user/login`
document until the existing readiness deadline; unknown origins still stop and
no credential is entered before the IdP form is ready. It does not reload,
renavigate, reset a gate, or retry a credential click. Fixed stage names and
click/POST-completion booleans accompany recovery responses; no URL, DOM text,
exception text or credential is returned. Integration remains 2.4.18.

An actual-class offline boundary test fails on 2.4.18 and passes with the fix.
It exercises browser setup, primary flow, protected-data capture, private state
write and endpoint/gate behavior using inert Playwright wire doubles, not a
real browser/provider. The earlier one-second deployed failure has no stage
diagnostics, so the reproduced defect is not proof of that attempt's cause.
Existing manual-required breaker state is intentionally preserved by updates;
this change does not authorize or automatically rearm another login attempt.

## 2.4.20 manual MFA origin correction

Reported live evidence from the single authorized manual primary sign-in on
2026-12-28, 19:45:25–19:46:03 EST: one LOG IN click, then app MFA_REQUIRED.
The app reported selecting email delivery via the footer “Email Us Opens in
new window”, followed by no code-send control on an account page (LOG OUT,
MyDashboard, Profile, MySmartEnergy). Two fresh strict PSEG-email Gmail reads
found zero codes; OTP calls were zero. No further authentication was authorized
or performed for this correction. These are supplied observations, not a new
live test or proof of a genuine provider MFA challenge.

The reproduced defect was a cached IdP URL followed by a content-read redirect
to account HTML. Broad MFA keywords in that HTML incorrectly enabled the
substring Email selector and clicked the contact link. Manual login now checks
the exact HTTPS identity origin after settling, before classification. Exact
visible labels scoped to authentication controls replace substring factor/send
selectors; account/untrusted pages cannot receive factor, send or OTP actions.
Unknown controls or CAPTCHA stop. Trust is rechecked across awaited DOM reads,
visibility checks and actions. A legitimate account landing follows the existing
energy navigation and real verified session capture, rather than returning a
false MFA_REQUIRED. Unattended recovery, its gate, and integration 2.4.18 are
unchanged; only the automation app becomes 2.4.20.

The existing pending-challenge API remains the only two-phase continuation:
use its real provider code only when a recognized visible OTP form exists on
the trusted identity page. A preexisting OTP field causes no send; a new send
is attempted at most once, with uncertain results stopping rather than retrying.
No fabricated OTP, repeated credential submission, new rearm/override or
CAPTCHA/stealth improvement is introduced. No runtime gate/config was changed.

Offline regressions call the actual simulate_realistic_browsing method with
inert DOM/wire doubles, including real energy readiness/capture/private state
write. The pre-fix run returned MFA_REQUIRED for the redirect/contact fixture;
the fixed run captures the energy session with no footer/factor/send/OTP action.
Additional fixtures cover a single genuine factor/send, supplied-code completion,
hidden controls, unknown/CAPTCHA pages, hostile origins, navigation during
visibility/factor/send, an existing OTP field and uncertain-send secret redaction.
These do not prove current provider labels or delivery behavior: unfamiliar
labels, delayed forms or iframe-only challenges fail closed and require human
review. No installed browser/provider, deployment, or long-term renewal was
verified. A new live attempt still requires separate explicit authorization.

## Deployment acceptance (operator, after merge)

No live provider operation is part of offline tests or PR preparation.

- Back up installed files/private HA/app state; verify source commit and both
  versions. Preserve primary credentials and all secondary access.
- Enable only primary opt-in without invoking Configure's sign-in action.
- At most one controlled primary recovery when scheduled session is rejected.
  If blocked/challenged, stop and request manual participation; do not force
  reset/retry or request a new code unattended.
- Require fresh protected ChartData plus actual HA import completion, not HTTP
  200/dashboard URL/service acceptance. Check import/export, tariffs, unique
  statistic IDs, existing recorder history and no backfill.
- Observe next scheduled :00/:30 polls beyond previous ~37min failure interval;
  verify no credential loop or code-delivery interactions.
- Authorized app/Core restart: verify normal data collection and persisted
  cooldown/blocked state without another login. Record commit, versions,
  timestamps, outcome categories/import completion only; redact identity,
  query URLs, credentials, cookies and OTP values.
- First recovery success is not proof of long-term renewal. Keep an active
  completion/watch path until scheduled-poll and restart checks finish, or
  report the concrete outstanding operator/provider blocker.
