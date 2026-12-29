# Finite recovery decisions (app 2.4.24 / integration 2.4.26)

Built on merged PR #42 (39b243c). Offline only; no restoration claim.
The reported 15:00 operation stopped before credentials, but its exact selector
was not retained. The prior synthetic informational-alert reproduction does NOT
establish that this was the live cause.

One synchronous read-only DOM evaluation returns only fixed matched_category
and form readiness. The Python typed decision attaches the caller's trusted
document_class. OTP, factor and CAPTCHA take priority over generic alerts;
existing provider error-container structure is auth_error, not proof of MFA.
Visible role=alert is generic_alert irrespective of its English text. Unknown
invalid or ambiguous controls stop. Hidden templates and passive anchor links
are not challenges. Visibility follows the pinned Playwright semantics, including
display:contents visible descendants, both nonzero dimensions and closed-details
handling. Actual-controller regressions cover visible contents factor/alert
stops and invisible zero-height/closed-details controls. Unknown driver failures
remain failures, never permission.

There is no evidence-backed safe informational-alert allow-rule for the identity
page. Inventing one or ignoring all alerts would weaken the boundary. Accordingly
both informational-looking and unknown identity alerts stop as
document_unclassified/generic_alert, not human_action_required. This is a
classification and readiness correction, diagnostic-only for that unresolved
live stop; it cannot honestly be advertised as restoring automatic recovery.
The existing exact bootstrap loading-document alert behavior is preserved:
wait for its normal redirect within the original deadline, never submit there.

The existing controller revalidates classification after filling, acts on pinned
same-document handles, and preserves the sole credential action, guarded POST
transport, durable reservation/cooldown and zero factor interactions. Verification,
authoritative post-verification storage/cookie snapshot, HA validation and
recorder-return import milestones are unchanged. No recorder IDs/history,
Energy preferences, backfill, scheduler or live state changes are included.

## Minimal next acceptance evidence

Parent owns publication, user merge and separately authorized deployment. Do
not clear the breaker or repeat MFA just for logging. At the next already
permitted ordinary operation collect the same operation_id across app and HA:
fixed document_class, matched_category, stage, credential milestones, protected
verification/persistence and HA acceptance/import result. No text/DOM/URLs,
selectors, credentials or account identifiers are admissible. A generic_alert
still does not justify any bypass or fresh factor action. If it remains unresolved,
request separately authorized private UI-semantic evidence before defining a
positive allow-rule. A specific challenge remains a stop, not a problem to solve.
Fresh data beyond previous coverage, subsequent unattended poll and separately
approved restart persistence remain required for an actual restoration claim.
