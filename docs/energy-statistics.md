# Grid imports, exports, and backfills

## TOU compatibility correction in 2.4.24

A TOU chart can include empty base-meter legend/identity markers whose names
also match the flat (180) pattern. Integration 2.4.22's initial format guard
incorrectly counted those empty markers as a competing flat energy source.
2.4.24 preserves the existing TOU path when all flat-named entries contain
explicitly empty data lists. The markers remain present for the TOU decoder's
matching-generation identity validation. No readings are dropped or rewritten.

Both flat and TOU populated representations still cause an ambiguity error,
even if every reading in one channel is zero. Missing, null or malformed data
is not considered harmless empty metadata. There is no automatic selection of
a total versus its breakdown, no net-to-gross conversion, and no new backfill.
An empty TOU legend entry likewise does not block a verified flat channel pair.

This correction is demonstrated by synthetic full-envelope regressions, not a
capture of any live account's response. To confirm applicability to a specific
refusal, the only additional evidence needed is whether flat-named entries are
empty lists and TOU entries contain points (plus series types/counts); no meter
identifiers, readings, timestamps, credentials or raw response is required.
After separately approved installation, verify the ordinary current-data update
and existing four TOU statistic IDs before considering any historical import.
Automation app remains 2.4.22; no new login, gate reset or Energy changes are
part of this parser correction.

## Flat-rate grid channels in 2.4.22

Integration 2.4.22 adds conservative support for the evidenced flat chart shape:
one empty column named `Meter #123g (180)` and exactly two columns both named
`Meter #123 (180)`, each explicitly labelled kWh by its tooltip suffix. These
are synthetic identifiers, not reporter data. Actual meter identities must
match exactly; identifiers are never removed or normalized to merge meters.
The populated channels must have identical, contiguous hourly timestamps,
finite numeric readings without nulls, one nonnegative channel and one
nonpositive channel across the entire range. Their order does not matter.
The g marker alone never implies zero exports. Zero readings in a populated
channel are preserved; two all-zero channels are directionally ambiguous and
are rejected. A single mixed-sign net series is not split into supposed gross
flows. The (180) text is a recognized format boundary, not an inferred tariff
or register definition. Other flat formats/custom names are not yet supported.

The preserved directional grid energy uses **psegli:flat_usage** (grid import)
and **psegli:flat_export** (grid return), with increasing kWh sums. These are not
whole-house consumption or total solar generation. Mixed flat/TOU responses
and additional possibly overlapping energy channels are rejected rather than
double-counted. Existing TOU identifiers/history, recorder reconciliation,
DST rejection, offsets and backfill limits remain unchanged. Flat channels
currently require identical complete coverage; sparse or ambiguous responses
stop safely instead of synthesizing missing readings.

### Manual reporter acceptance

1. After release/install approval, update the **entire** integration directory
   (including flat.py) to 2.4.22 and restart Home Assistant. Automation app stays
   2.4.21; this parser change requires no new login or recovery setting.
2. Let the ordinary current-data update run, or explicitly choose a bounded
   psegli.update_statistics request with days_back: 0 (yesterday/today).
   Updating files itself does not initiate a historical backfill.
3. Check Actions errors, the statistics-committed log, and Developer Tools →
   Statistics for both flat IDs and expected dates. In Energy, explicitly select
   PSEG Flat Usage for grid consumption and PSEG Flat Export for returned energy.
   Do not select a total and overlapping TOU breakdown for the same energy.
   Existing Energy preferences are not edited automatically.
4. Compare the matching interval with the portal's separate grid channels.
   Only after current data is correct, optionally request a small historical
   backfill. On error inspect existing coverage before rerunning; prior windows
   may already be committed. Do not repeat login/MFA to solve a format error.

Validation is offline with wholly synthetic fixtures and mocked recorder/HTTP
interfaces. The reporter's redacted snippets do not prove original names share
the same identifier: if actual names differ, runtime matching rejects them.
Only then clarify the meter relationship (without disclosing its identifier).
No reporter end-to-end resolution, live writes or deployment is claimed.

## Time-of-use grid channels

PSEG's bidirectional meters expose separate import and export channels. Default
labels such as `Meter #123g - Off-Peak` identify generation with a `g` suffix;
those negative kWh become positive export statistics. Consumption channels stay
positive. The writer preserves gross imports and exports independently, sums
multiple meters once per tariff/hour, and rejects unexpected signs, nonfinite
values, duplicate hours, and non-hourly timestamps.

Existing `psegli:off_peak_usage` and `psegli:on_peak_usage` identifiers are
preserved. The new `psegli:off_peak_export` and `psegli:on_peak_export` series
can be selected as the matching Energy grid sources' energy returned to grid.
Custom portal channel names that remove the default meter label need a mapping
change before importing. Exports measure grid feed-in, not total solar output.

ChartData encodes New York wall-clock labels as UTC-looking epochs. Conversion
uses `America/New_York` for the date's UTC offset rather than a fixed four-hour
shift. Duplicate hours and ambiguous/nonexistent local DST labels are rejected instead of guessed. A backfill containing the autumn repeated hour cannot complete until the provider supplies an unambiguous representation or that date is repaired separately. Null readings are rejected, not converted into zero.

`psegli.update_statistics` accepts `days_back` from 0 through 365 and
`exports_only` (default false). Zero requests yesterday through today. Fetches
use inclusive windows of at most 28 days because PSEG silently truncates large
hourly responses. Use `exports_only: true` to add export history without
rewriting imports. A backfill fetches through the present. Each window also immediately reconciles every later recorded cumulative row by its delta, preserving later hourly energy even if a subsequent fetch fails. A window omitting an already recorded hour is rejected; out-of-window responses are rejected. This does not prove a newly requested range is complete: the portal can omit unrecorded hours, and no synthetic energy is invented.

Imports share a lock and wait for recorder commits before reading offsets and
before returning. Offset lookups include older history, including export gaps
longer than seven days. New series receive a zero baseline one hour before the
first reading so the Energy dashboard includes that hour. Every series is
validated and its offset resolved before any writes for that window are queued;
earlier windows remain committed and cumulative tails remain consistent if a later window fails. Empty matching windows stop the backfill rather than being silently skipped. Recorder queue completion is not independent physical/provider validation.

The existing native HA timer, scoped-cookie persistence, saved-browser-only
renewal, and explicit-only MFA behavior are unchanged. Imports defer until Core
is running; no new perpetual startup task is introduced.

Validation for this consolidation is offline only: unit tests isolate recorder
with an in-memory queue and HTTP/browser dependencies with mocks. No PSEG
credentials or provider traffic were used, and no live recorder/deployment is
claimed. Recorder signatures and metadata were checked against official Core
2026.10.4 source. Modern mean_type/unit_class metadata is supplied when supported,
with a legacy fallback for the declared older-Core minimum.

To roll back the code, restore the previous integration directory and restart
Core. Remove the two export selections from Energy preferences if reverting to
a version without exports; retain their recorded history. Existing imports and
their identifiers remain in place.
