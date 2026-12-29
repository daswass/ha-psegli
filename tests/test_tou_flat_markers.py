"""Synthetic TOU envelopes with non-measuring base meter legend markers."""
import unittest
from unittest.mock import patch
from test_flat_series import column, fixture, parse
from chart_client.statistics import directional_points
import test_statistics as recorder_support


def envelope():
    meter = "Meter #123 (180)"
    marker = "Meter #123g (180)"
    result = [column(marker, []), column(meter, [])]
    for tariff, usage, export in (("Off-Peak", [2, 0, 3], [-1, 0, 0]),
                                  ("On-Peak", [0, 4, 0], [0, -2, 0])):
        result += [column(meter + " - " + tariff, usage),
                   column(meter + " - " + tariff, export)]
    return result


class TOUFlatMarkersTests(unittest.TestCase):
    def test_complete_tou_envelope_matches_pre_flat_directional_energy(self):
        expected = {"psegli:off_peak_usage": [2, 0, 3], "psegli:off_peak_export": [1, 0, 0],
                    "psegli:on_peak_usage": [0, 4, 0], "psegli:on_peak_export": [0, 2, 0]}
        for items in (envelope(), envelope()[::-1]):
            grouped = directional_points(parse(items))
            self.assertEqual({k: [v for _, v in p] for k, p in grouped.items()}, expected)
        # Restore the pre-flat decoder boundary, not a second hand-written
        # expected result: the TOU interpretation must remain byte-for-byte.
        with patch("chart_client.psegli.flat_columns", lambda items: items):
            previous = directional_points(parse(envelope()))
        self.assertEqual(directional_points(parse(envelope())), previous)

    def test_empty_base_marker_needs_no_flat_units_because_it_has_no_energy(self):
        items = envelope()
        for item in items[:2]: item.pop("tooltip")
        self.assertEqual(len(directional_points(parse(items))), 4)

    def test_populated_flat_with_tou_still_rejected_even_zero_only(self):
        for values in ([0, 0, 0], [1, 0, 0], [-1, 0, 0]):
            items = envelope(); items[1] = column(items[1]["name"], values)
            with self.assertRaisesRegex(ValueError, "mixed flat and TOU"): parse(items)
        with self.assertRaises(ValueError): parse(envelope() + fixture(meter="456"))

    def test_null_missing_malformed_marker_data_not_treated_as_empty(self):
        for data in (None, {}, "", [None]):
            items = envelope(); items[0]["data"] = data
            with self.assertRaises(ValueError): parse(items)
        items = envelope(); del items[0]["data"]
        with self.assertRaises(ValueError): parse(items)

    def test_base_empty_marker_not_stripped_from_tou_pair_identity_checks(self):
        items = envelope(); items[0]["name"] = "Meter #456g (180)"
        with self.assertRaises(ValueError): parse(items)

    def test_empty_tou_metadata_does_not_block_valid_flat_pair(self):
        items = fixture() + [column("Meter #123 (180) - Off-Peak", [])]
        self.assertEqual(set(directional_points(parse(items))), {"psegli:flat_usage", "psegli:flat_export"})

    def test_forged_direction_on_empty_marker_never_creates_statistics(self):
        items = envelope()
        for item in items[:2]: item["flat_direction"] = "usage"
        self.assertEqual(len(directional_points(parse(items))), 4)


class TOUEnvelopeRecorderTests(unittest.IsolatedAsyncioTestCase):
    setUp = recorder_support.RecorderTests.setUp
    drain = recorder_support.RecorderTests.drain
    execute = recorder_support.RecorderTests.execute
    read = recorder_support.RecorderTests.read
    enqueue = recorder_support.RecorderTests.enqueue

    async def test_tou_marker_envelope_writes_only_four_existing_ids(self):
        chart = parse(envelope())
        await recorder_support.pseg.async_import_usage(None, chart)
        self.assertEqual(set(self.rows), {"psegli:off_peak_usage", "psegli:off_peak_export",
                                          "psegli:on_peak_usage", "psegli:on_peak_export"})
        previous = {key: dict(rows) for key, rows in self.rows.items()}
        await recorder_support.pseg.async_import_usage(None, chart)
        self.assertEqual(self.rows, previous)
