# Precredential navigation: diagnostic-only candidate

## Supplied history and limits

Starting source is main 20225cf, including already-merged PR #39 / integration
2.4.22. Its flat-rate support and all four TOU statistic IDs are preserved.
The supplied 2026-12-29 live evidence records:

- 06:00 EST: resume at account_sso_bootstrap, saved_session_rejected.
- 06:00:43 EST: recovery at account_login_navigation, operation_error,
  unknown outcome, zero credential clicks and no credential POST observed.
- 06:30 EST: gate_blocked.

The old response did not retain the exception or distinguish the initial goto
from subsequent page/location/human-action inspection. **The historical cause
remains unknown.** This work neither inspected live provider/HA state nor
performed authentication, import, deployment, SSH, Core/service operations,
gate rearm or publication. There is no restoration claim.

## Offline investigation

The existing Python venv has no Playwright Python package. No dependency was
installed. An already-installed Node Playwright driver and locally cached
Chromium were available and successfully exercised against an inert HTTP server
bound only to 127.0.0.1. Browser fixture navigation never used provider hosts.
All nonlocal page requests are aborted; output is finite flags/counts only.

In 30 rapid JavaScript-redirect trials, DOMContentLoaded goto followed by the
primary flow's all()/is_visible() locator semantics produced zero initial-goto
errors and zero inspection errors. A settled wait-for-DOMContentLoaded/content
read after landing also produced zero errors. This does **not** reproduce a
benign primary navigation bug, and does not justify adding settling/retries to
automatic authentication.

The fixture separately demonstrates an execution-context-destroyed error by
explicitly interrupting an in-flight JavaScript read; this is not the actual
primary flow's locator sequence. It also demonstrates a real initial-goto
timeout, closed-page error and direct ambiguous-locator error. Two matching
alerts do not make primary visible() ambiguous because it enumerates nth
locators; duplicate LOG IN buttons are counted rather than clicked. Visible
OTP and CAPTCHA fixtures remain detectable. No credential or form action is
performed: zero POSTs and zero external page requests.

Ordinary recovery setup already loads the account's private saved storage and
stable user agent without manual-path stealth scripts, permissions, custom
headers or request interception. The localhost browser fixture verifies inert
saved cookies/local storage load and a separate fresh context starts empty.
Manual login's settled_page_content reads may retry navigation-related read
failures up to three times; automatic primary_attempt does not use that helper.
These source differences and local fixtures do not establish that any difference
caused the live failure. No manual behavior or browser setup was changed.

## Minimal diagnostic change

Keep existing reason/stage/outcome semantics. Before a credential click only,
annotate a raised exception with two allowlisted optional detail fields:

- precredential_step: initial_goto, account_location_inspection,
  human_action_inspection, credential_form_inspection, credential_fill.
- precredential_error: timeout, navigation, page_closed, locator_ambiguity,
  inspection_exception.

Driver text is inspected privately only for a small fixed classification; no
exception name/text, URL, DOM, account data, cookie, credential or reading is
stored or exported. Unrecognized errors use inspection_exception. These are
operational categories, not proof of bad credentials, provider rejection or a
particular redirect. Existing top-level operation_error/timeout reasons stay
unchanged. A Python driver timeout can therefore remain operation_error with
the new timeout detail. Initial goto is distinguished from later inspection;
normal readiness timeout/human-action stops retain their existing stages.

The handler annotates and re-raises; it never continues to credentials, retries,
performs an extra request, changes a gate or relaxes unknown/CAPTCHA boundaries.
Cancellation propagates without exception evidence. Post-click and subsequent
energy/protected-data exceptions are not mislabeled as precredential. One-click
limits, credential POST completion, protected capture, cleanup, auth lock,
blocked persistence and cooldown remain unchanged.

## Packaging

Both separately shipped sanitizers must preserve the new fields; their contract
files remain byte-identical. Candidate versions are automation app **2.4.22**
and integration **2.4.23**, avoiding reuse of PR #39's integration 2.4.22.
This is **not app-only**. Existing installations remain unchanged pending
review, release and separately authorized deployment. No commit/publication is
part of this work. Older integration versions safely discard the new details,
so updating only the app would lose the needed HA-side evidence.

## Verification and reproduction

```sh
/private/tmp/ha-psegli-consolidation-venv/bin/python -m unittest discover -s tests -q
/private/tmp/ha-psegli-consolidation-venv/bin/python -m unittest discover -s tests -p test_precredential_evidence.py -q
node tests/precredential_browser_fixture.cjs /path/to/existing/playwright /path/to/cached/chromium
```

No automatic dependency/browser download occurs. On this host the driver was
already in the workspace tools/playwright/node_modules/playwright directory;
the cached executable was Chromium revision 1181. The Node fixture is a separate
explicit test, not silently skipped or counted as Python browser coverage.

Baseline: **242 tests passed**, including #39/issue #17 flat-rate and existing
TOU/statistics tests. Red: new detail fields were absent (six case failures plus
contract assertion); cancellation already passed. Green: **248 tests passed**
with six new test methods. They exercise the actual primary_attempt and
FastAPI ASGI routing/JSON for all eight error cases, persistent blocked state on
another invocation, cleanup and auth-lock release, exact-type redaction,
cancellation and post-submission failures. A real localhost HTTP transport test
runs the actual aiohttp HA helper through a loopback server into that ASGI app
and checks one POST and safe preserved HA evidence. Browser operations in these
Python tests are inert doubles, not real provider/browser login. Separately,
the Node fixture runs real Chromium and the browser primitives described above;
it is not an end-to-end Python primary_attempt run because that driver is absent.

Residual limits: driver-message wording may change and fall back safely to
inspection_exception; no historic cause can be recovered; no successful
renewal, provider behavior or long-term durability has been demonstrated. New
live acceptance still requires separate explicit authorization. Never clear a
gate, retry authentication or send a code to obtain missing diagnostics.
