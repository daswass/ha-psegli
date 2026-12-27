# Review of contributor PRs 18, 19, and 20

Base: main 4fea546 (integration/app 2.4.11). All three original commits are by
Peter Salanki <peter@coreweave.com>; the consolidation credits that source author.
Their descriptions report live tests by the contributor; those are not claimed
as validation of this replacement.

## #18 — 5885d07

Modern recorder mean_type NONE and energy unit_class were already on main.
Preserve them in the extracted writer and adopt its older-Core fallback (the
HACS minimum remains 2024.12). Tests cover both metadata branches and both
existing tariff IDs. Do not restore the obsolete writer or its AST-only tests.

## #19 — e3ae77e

Main already has stronger scoped-cookie rotation/deletion, durable private
session state, explicit-only MFA, saved-state-only renewal, and native per-entry
timer cancellation. Retain those implementations unchanged. Adopt the missing
nonempty Dashboard verification-token validation and HTML-attribute-order-safe
parsing; keep transport failures distinct from rejected authentication in usage
fetches too. Keep the existing ConnectionError interface instead of adding a
redundant custom exception. Do not adopt automatic startup credential login,
five-minute maintenance, or older pending-MFA/global-loop logic.

## #20 — 53eb0f7

Adopt extracted directional statistics, positive gross export series, strict
sign/finite/hour validation, meter aggregation, zeros, exports-only backfills,
explicit inclusive <=28-day fetches, New York date-specific offsets, serialized
fetch/write and recorder queue waits, long-gap offsets, and first-hour anchors.
Preserve main's measured-series-versus-zero-overlay preference and native timer.

Independent review found issues fixed beyond the original proposal:

- Correct older windows now reconcile every later recorded cumulative row
  immediately; later fetch failure cannot leave inconsistent tails.
- A replacement missing an already recorded hour is rejected before writing.
- Stale/out-of-window responses and empty matching windows stop the backfill.
- Missing readings are errors, never fabricated zero energy.
- Ambiguous or nonexistent DST labels fail closed rather than guessing fold 0.
- A whole-module import smoke test prevents schema dependencies being lost
  during extraction (independent QA caught and verified this fix).

Limitations: unknown missing provider hours cannot be proven absent/completed;
DST-ambiguous portal dates require unambiguous provider data or separate repair.
Earlier windows remain committed on later failure. Reading/reconciling retained
history is deliberately correctness-first and can be expensive on large histories.
The inherited fixed IDs are installation-wide and this does not add multi-account
support. No unattended MFA, app changes, provider traffic, deployment, push,
merge, or release is part of preparing this checkout.

## Verification

- Isolated Python venv: requests, beautifulsoup4, fastapi, python-multipart,
  voluptuous; no Home Assistant installation required.
- python -m unittest discover -s tests -v: offline mocked HTTP/browser/recorder.
- python -m compileall -q custom_components tests; git diff --check.
- Recorder signatures/mean_type/unit_class checked against official Core
  2026.10.4 source, not a live recorder database.
- Source integration version 2.4.12 is unreleased; app remains 2.4.11.
