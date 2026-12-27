# Grid imports, exports, and backfills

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
