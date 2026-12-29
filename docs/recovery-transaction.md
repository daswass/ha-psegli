# Recovery transaction candidate (integration 2.4.25 / app 2.4.23)

This is an offline-tested candidate, not proof that provider policy permits
unattended login, not a restoration claim, and not authorization to deploy or
start another live login/MFA cycle. All existing opt-in, durable breaker and
30-minute success-cooldown rules are unchanged, including blocking after a
precredential failure. No automatic rearm or second credential action is added.

## Ownership and results

The add-on's existing auth lock owns the browser context, account-specific
storage and credential permission. HA's existing SessionLock owns its scoped
HTTP jar, chart context, persistence and recorder writes. No new independent
mutators or scheduled tasks exist. A RecoveryTransaction records a random
operation_id and separate credential-effect, protected_verified and
storage_persisted milestones. The existing response sanitizer bounds these
fields; cookie candidates retain a sanitized receipt through the compatible
SessionCandidate string interface. A candidate is not an accepted HA session.

The primary controller classifies the exact known bootstrap document before
inspecting identity UI. It waits within one deadline without reloads. Each
credential fill and the sole submit boundary rechecks trusted identity origin.
A read invalidated by an explicitly recognized Playwright navigation error can
be reacquired only after main-frame replacement (or a changed allowlisted URL
for inert test doubles), inside the same deadline. Unknown errors, closed pages,
untrusted destinations and ambiguous controls stop; there is no challenge
solving, factor action, credential retry or exception-driven gate reset.

The durable gate still reserves before browser work. The transaction separately
marks submission uncertain before the UI click. Neither a missed request event
nor a local navigation failure grants another credential attempt. Cancellation
and restart remain blocked under the original gate policy. A narrowly scoped
request guard forwards the sole normal UI form/JSON credential POST with
Playwright route.fetch, zero transport retries and zero followed redirects,
then fulfills the original browser request with its response. It does not guess
an endpoint, alter credential fields, or interact with challenge UI. Method-
preserving 307/308 responses are stopped before Chromium can replay their POST
body outside the route hook. Unsupported nonempty POST encodings also stop.
The owned page's route handlers are drained before teardown. This is a stricter
transport safety boundary, not stealth or a replacement login flow; provider
interoperability with this transport remains unverified and requires review
before a separately authorized live acceptance.

Manual completion, saved-session readiness and primary recovery share
finalize_session: verify protected numeric ChartData, capture the current target
cookies and browser storage after verification (including rotations), persist,
then prepare the handoff. Manual gate write is a separate outcome after that
finalization. Browser verification does not prove HA transport acceptance.

HA transaction candidates validate the HA HTTP dashboard and its intended
hourly Chart context/data path before acceptance. InvalidAuth alone means
rejected authentication; parser/transport errors stop without another login.
The operation ID ties browser evidence to ha_accepted and import_committed log
milestones. The latter is emitted only after the existing recorder-backed import
returns. A parser/recorder failure does not undo or repeat successful login.

## Reproducible offline checks

Use the existing unittest environment for the complete suite. Real browser tests
are explicitly opt-in and must run separately because legacy unit fixtures
install inert Playwright modules in sys.modules:

    python -m unittest discover -s tests -q
    PSEG_BROWSER_TESTS=1 python -m unittest discover -s tests -p test_recovery_browser.py -v

Browser environment: maintained Python Playwright 1.54.0, aiohttp, existing
requests/BeautifulSoup test dependencies and installed Chromium. PSEG_CHROMIUM
can identify a compatible executable; the default is the existing macOS cache.
No provider traffic is needed. A loopback-only aiohttp server serves synthetic
bootstrap/identity/account/energy pages and protected ChartData. Browser routing
blocks non-local targets. APIRequestContext and HA requests target only that
loopback server. Trust predicates/endpoint identity are adapted to loopback;
the production Python controller, locator operations, DirectVerifier protected
check, session capture/persistence and HA client/parser execute, not a Node
approximation or mocked success result.

Fixtures include visible challenge/unknown location/ambiguous controls (zero
credential posts), one normal credential POST, an interrupted response and lost-header browser replay,
cancellation with durable restart blocking, actual main-frame replacement
interrupting a read, post-verification cookie rotation/persisted state reload,
and both TOU and flat chart envelopes through the actual HA HTTP client/parser.
Unit contracts separately cover unknown errors, closed-page stopping, protected
failure, persistence failure, receipt boundaries, stale-setting protection,
recorder/import results and no credential fallback on data/transport failure.

The baseline production controller reproduces a transient bootstrap alert
refusal in this controlled fixture; that proves the tested boundary, not the
exact exception observed in any previous live run.

## One separately authorized live acceptance, owned by the parent

Before running anything, record the installed commit/versions, existing energy
coverage, recovery policy/breaker state and the next ordinary poll times. Do not
reset the breaker or request fresh MFA merely to collect more diagnostics.

The parent collector must actually retrieve sanitized add-on and HA receipts,
match operation_id and server timestamps, evaluate the milestones, and return
the result. A timer that only prints a reminder is not collection or completion.

Required receipt chain:
1. Ordinary session read, saved-session attempt and (only if needed/allowed)
   the single primary attempt; credential request/response counts and zero
   factor delivery. A visible provider challenge is a bounded stop, not a bug
   to bypass or a promise of MFA-free operation.
2. Fresh protected verification, post-verification state persistence and
   explicit gate-write result. None substitutes for HA acceptance.
3. HA intended-path validation and ha_accepted for that operation; then
   import_committed plus independent evidence of energy dates newer than the
   prior recorded window. Check unchanged TOU/flat source semantics.
4. The next ordinary unattended poll succeeds without another human action.
   At a separately approved restart, scoped cookie/storage state and durable
   breaker behavior survive. No historical backfill is implied.

Stop at a missing/contradictory receipt; report the exact boundary rather than
starting a different login path or another expensive MFA cycle. Actual normal
unattended recovery and continued fresh imports remain unverified until this
chain is observed. Provider-required MFA may remain necessary.
