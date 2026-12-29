"""Synthetic-only flat grid fixtures; no reporter identifiers/readings/epochs."""
import copy
from datetime import datetime, timezone
import unittest

from test_chart_series import PSEGLIClient
from chart_client.statistics import directional_points

BASE = datetime(2025, 2, 4, 12, tzinfo=timezone.utc).timestamp() * 1000


def column(name, values):
    return {"name": name, "type": "column", "tooltip": {"valueSuffix": " kWh"},
            "data": [{"x": BASE + i * 3600000, "y": y, "v": False}
                     for i, y in enumerate(values)]}


def fixture(usage=(2, 0, 3), export=(-1, 0, -2), meter="123"):
    return [column(f"Meter #{meter}g (180)", []),
            column(f"Meter #{meter} (180)", usage),
            column(f"Meter #{meter} (180)", export)]


def parse(items):
    return PSEGLIClient._parse_data(None, {}, {"Data": {"series": items}})["chart_data"]


class FlatSeriesTests(unittest.TestCase):
    def test_conserves_both_channels_without_netting_in_either_order(self):
        for items in (fixture(), fixture()[::-1]):
            chart = parse(items)
            grouped = directional_points(chart)
            self.assertEqual(set(grouped), {"psegli:flat_usage", "psegli:flat_export"})
            self.assertEqual([v for _, v in grouped["psegli:flat_usage"]], [2, 0, 3])
            self.assertEqual([v for _, v in grouped["psegli:flat_export"]], [1, 0, 2])
            self.assertEqual(set(directional_points(chart, exports_only=True)), {"psegli:flat_export"})

    def test_zero_export_is_observed_not_inferred_from_empty_marker(self):
        self.assertEqual([v for _, v in directional_points(parse(fixture(export=(0, 0, 0))))["psegli:flat_export"]], [0, 0, 0])
        for items in (fixture()[:2], fixture()[:1], fixture(usage=(0, 0, 0), export=(0, 0, 0))):
            with self.assertRaises(ValueError): parse(items)

    def test_unexpected_signs_and_single_net_rejected(self):
        for a, b in (((1, -1, 0), (-1, 0, 0)), ((1, 1, 0), (1, 0, 0)), ((-1, 0, 0), (-2, 0, 0))):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError): parse(fixture(a, b))
        with self.assertRaises(ValueError): parse(fixture(usage=(1, -1, 0))[:2])

    def test_exact_marker_and_channel_identity_required(self):
        for index in (0, 1, 2):
            items = fixture(); items[index]["name"] = items[index]["name"].replace("123", "456")
            with self.subTest(index=index), self.assertRaises(ValueError): parse(items)
        for index in (0, 1, 2):
            items = fixture(); items.append(copy.deepcopy(items[index]))
            with self.assertRaises(ValueError): parse(items)
        items = fixture(); items[0]["data"] = copy.deepcopy(items[2]["data"])
        with self.assertRaises(ValueError): parse(items)

    def test_explicit_units_and_format_required(self):
        for index in (0, 1, 2):
            for unit in ("", "Wh", "kW", "USD"):
                items = fixture(); items[index]["tooltip"]["valueSuffix"] = unit
                with self.assertRaises(ValueError): parse(items)
            items = fixture(); items[index]["type"] = "areaspline"
            with self.assertRaises(ValueError): parse(items)

    def test_invalid_values_points_and_timestamps(self):
        for key, values in (("y", [None, True, "2", float("nan"), float("inf")]),
                            ("x", [None, True, "2", float("nan"), float("inf"), BASE + 1])):
            for value in values:
                items = fixture(); items[1]["data"][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError): parse(items)
        for point in ([BASE, 1], {}, {"x": BASE}):
            items = fixture(); items[1]["data"][0] = point
            with self.assertRaises(ValueError): parse(items)
        items = fixture(); items[1]["data"].append(copy.deepcopy(items[1]["data"][0]))
        with self.assertRaises(ValueError): parse(items)

    def test_coverage_alignment_holes_and_nulls_fail_closed(self):
        items = fixture(); items[2]["data"] = items[2]["data"][1:]
        with self.assertRaises(ValueError): parse(items)
        items = fixture()
        for item in items[1:]: del item["data"][1]
        with self.assertRaises(ValueError): parse(items)
        items = fixture()
        for item in items[1:]: item["data"][1]["y"] = None
        with self.assertRaises(ValueError): parse(items)

    def test_overlapping_representations_rejected(self):
        for name in ("Meter #123 - Off-Peak", "Meter #123 - On-Peak", "Total", "Meter #123 (999)"):
            with self.subTest(name=name), self.assertRaises(ValueError): parse(fixture() + [column(name, [1, 2, 3])])

    def test_temperature_allowed(self):
        temp = column("Temperature", [40, 41, 42]); temp["tooltip"]["valueSuffix"] = " F"
        self.assertEqual(len(directional_points(parse(fixture() + [temp]))), 2)

    def test_provider_direction_metadata_never_grants_classification(self):
        fake = column("Temperature", [2, 0, 3])
        fake["tooltip"]["valueSuffix"] = " F"
        fake["flat_direction"] = "usage"
        self.assertEqual(directional_points(parse([fake])), {})
        grouped = directional_points(parse(fixture() + [fake]))
        self.assertEqual([v for _, v in grouped["psegli:flat_usage"]], [2, 0, 3])
        items = fixture()
        for item in items: item["flat_direction"] = "net"
        self.assertEqual(len(directional_points(parse(items))), 2)

    def test_distinct_complete_meters_sum_once(self):
        grouped = directional_points(parse(fixture() + fixture(meter="456")))
        self.assertEqual(sum(v for _, v in grouped["psegli:flat_usage"]), 10)
        self.assertEqual(sum(v for _, v in grouped["psegli:flat_export"]), 6)

    def test_dst_invalid_hour_rejected(self):
        stamp = datetime(2025, 11, 2, 1, tzinfo=timezone.utc).timestamp() * 1000
        items = fixture(usage=(1,), export=(0,))
        for item in items[1:]: item["data"][0]["x"] = stamp
        with self.assertRaises(ValueError): parse(items)

    def test_flat_metadata_does_not_bypass_direction_checks(self):
        chart = parse(fixture()); chart["Meter #123 (180)"]["valid_points"][0]["value"] = -1
        with self.assertRaises(ValueError): directional_points(chart)
        chart = parse(fixture()); chart["Meter #123 (180)"]["flat_direction"] = "net"
        with self.assertRaises(ValueError): directional_points(chart)
