"""Regression tests for same-named PSEG chart overlays."""

import unittest

import sys
import types
from pathlib import Path
pkg = types.ModuleType("chart_client")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/psegli")]
sys.modules[pkg.__name__] = pkg
errors = types.ModuleType("chart_client.exceptions")
errors.InvalidAuth = type("InvalidAuth", (Exception,), {})
sys.modules[errors.__name__] = errors
from chart_client.psegli import PSEGLIClient


class ChartSeriesTest(unittest.TestCase):
    def test_column_overlays_do_not_replace_measured_usage(self):
        for name in ("Meter - Off-Peak", "Meter - On-Peak"):
            measured = {
                "name": name,
                "type": "areaspline",
                "data": [{"x": 1794614400000, "y": 1.5}, {"x": 1794618000000, "y": 0}],
            }
            overlay = {
                "name": name,
                "type": "column",
                "data": [{"x": 1794614400000, "y": 0}],
            }
            for series in ([measured, overlay], [overlay, measured]):
                with self.subTest(name=name, order=[s["type"] for s in series]):
                    parsed = PSEGLIClient._parse_data(None, {}, {"Data": {"series": series}})
                    self.assertEqual(
                        [p["value"] for p in parsed["chart_data"][name]["valid_points"]],
                        [1.5, 0],
                    )

    def test_standalone_column_series_remains_supported(self):
        name = "Meter - Off-Peak"
        series = [{"name": name, "type": "column", "data": [{"x": 1794614400000, "y": 2}]}]
        parsed = PSEGLIClient._parse_data(None, {}, {"Data": {"series": series}})
        self.assertEqual(parsed["chart_data"][name]["latest_value"], 2)

    def test_null_energy_is_not_silently_replaced_with_zero(self):
        with self.assertRaises(ValueError):
            PSEGLIClient._parse_data(None, {}, {"Data": {"series": [{
                "name": "Meter - Off-Peak", "data": [{"x": 1794614400000, "y": None}]
            }]}})


class PairedColumnsTest(unittest.TestCase):
    meter = "Meter #123 (194)"
    marker = "Meter #123g (194)"

    def column(self, tariff, values):
        return {"type": "column", "name": f"{self.meter} - {tariff}",
                "data": [{"x": 1794614400000 + i * 3600000, "y": value}
                         for i, value in enumerate(values)]}

    def parse(self, *columns):
        from chart_client.statistics import directional_points
        series = [{"name": self.marker, "type": "column", "data": []}, *columns]
        parsed = PSEGLIClient._parse_data(None, {}, {"Data": {"series": series}})
        return {key: [value for _, value in points]
                for key, points in directional_points(parsed["chart_data"]).items()}

    def test_weekend_zero_export_does_not_erase_import(self):
        for pair in (([2, 3], [0, 0]), ([0, 0], [2, 3]), ([0, 0], [0, 0])):
            self.assertEqual(self.parse(*(self.column("Off-Peak", v) for v in pair),
                                        self.column("On-Peak", []), self.column("On-Peak", [])),
                             {"psegli:off_peak_usage": [sum(v) for v in zip(*pair)],
                              "psegli:off_peak_export": [0, 0]})

    def test_inactive_tariff_preserves_hours_and_gross_flows(self):
        self.assertEqual(self.parse(
            self.column("Off-Peak", [2, None, 1]),
            self.column("Off-Peak", [-0.1, None, 0]),
            self.column("On-Peak", [None, 0, None]),
            self.column("On-Peak", [None, 4, None])),
            {"psegli:off_peak_usage": [2, 0, 1], "psegli:off_peak_export": [0.1, 0, 0],
             "psegli:on_peak_usage": [0, 4, 0], "psegli:on_peak_export": [0, 0, 0]})

    def test_reject_unexplained_or_inconsistent_pairs(self):
        for first, second in (([None], [None]), ([2], [None]), ([2], [1]),
                              ([2], [0, 0]), ([1, -1], [0, 0])):
            with self.subTest(first=first, second=second), self.assertRaises(ValueError):
                self.parse(self.column("Off-Peak", first), self.column("Off-Peak", second))

    def test_require_matching_generation_marker(self):
        self.marker = "Meter #999g (194)"
        with self.assertRaises(ValueError):
            self.parse(self.column("Off-Peak", [2]), self.column("Off-Peak", [0]))

    def test_markerless_rate_194_allows_only_unambiguous_usage_and_zero_export(self):
        for channels in (([2, 3], [0, 0]), ([0, 0], [2, 3])):
            series = [self.column("Off-Peak", values) for values in channels]
            parsed = PSEGLIClient._parse_data(None, {}, {"Data": {"series": series}})
            from chart_client.statistics import directional_points
            actual = {key: [value for _, value in points]
                      for key, points in directional_points(parsed["chart_data"]).items()}
            self.assertEqual(actual, {"psegli:off_peak_usage": [2, 3],
                                      "psegli:off_peak_export": [0, 0]})
        for channels in (([2], [-1]), ([2], [1]), ([0], [0])):
            with self.subTest(channels=channels), self.assertRaises(ValueError):
                series = [self.column("Off-Peak", values) for values in channels]
                PSEGLIClient._parse_data(None, {}, {"Data": {"series": series}})

    def test_missing_hour_requires_same_meter_and_timestamp(self):
        for meter, shift in (("Meter #456 (194)", 0), (self.meter, 3600000)):
            off = [self.column("Off-Peak", [None]) for _ in range(2)]
            on = [self.column("On-Peak", [v]) for v in (1, 0)]
            for item in on:
                item["name"] = meter + " - On-Peak"
                item["data"][0]["x"] += shift
            with self.assertRaises(ValueError):
                self.parse({"type": "column", "name": "Meter #456g (194)", "data": []},
                           *off, *on)

    def test_duplicate_hour_or_generation_label_is_rejected(self):
        usage = self.column("Off-Peak", [1])
        export = self.column("Off-Peak", [0])
        with self.assertRaises(ValueError):
            self.parse(usage, export, dict(export, name=self.marker + " - Off-Peak"))
        usage["data"] *= 2
        with self.assertRaises(ValueError):
            self.parse(usage, export)

class SparseExportColumnsTest(unittest.TestCase):
    meter = PairedColumnsTest.meter
    marker = PairedColumnsTest.marker
    column = PairedColumnsTest.column
    parse = PairedColumnsTest.parse
    def test_later_export_start_keeps_earlier_import_without_export_zeroes(self):
        usage=self.column('Off-Peak',[2,3,4,5])
        export=self.column('Off-Peak',[0,0,0,0]);export['data']=export['data'][2:]
        for columns in [(usage,export),(export,usage)]:
            result=self.parse(*columns)
            self.assertEqual(result['psegli:off_peak_usage'],[2,3,4,5])
            self.assertEqual(result['psegli:off_peak_export'],[0,0])
    def test_sparse_direction_inactive_tariff_uses_own_sibling(self):
        off_u=self.column('Off-Peak',[2,None,3,None])
        on_u=self.column('On-Peak',[None,4,None,5])
        off_e=self.column('Off-Peak',[0,None,0,None]);off_e['data']=off_e['data'][2:]
        on_e=self.column('On-Peak',[None,0,None,-1]);on_e['data']=on_e['data'][2:]
        result=self.parse(off_u,off_e,on_u,on_e)
        self.assertEqual(result['psegli:off_peak_usage'],[2,0,3,0])
        self.assertEqual(result['psegli:on_peak_usage'],[0,4,0,5])
        self.assertEqual(result['psegli:off_peak_export'],[0,0])
        self.assertEqual(result['psegli:on_peak_export'],[0,1])
    def test_export_internal_hole_still_fails(self):
        usage=self.column('Off-Peak',[1,2,3]);export=self.column('Off-Peak',[0,0,0]);del export['data'][1]
        with self.assertRaisesRegex(ValueError,'interior'):self.parse(usage,export)
    def test_import_sibling_cannot_fill_unknown_export_hour(self):
        off_u=self.column('Off-Peak',[1,None]);on_u=self.column('On-Peak',[None,2])
        off_e=self.column('Off-Peak',[0,None]);on_e=self.column('On-Peak',[None,0]);on_e['data']=on_e['data'][:1]
        with self.assertRaisesRegex(ValueError,'both tariffs'):self.parse(off_u,off_e,on_u,on_e)
    def test_nonfinite_or_nonnumeric_channels_fail(self):
        for value in [float('nan'),float('inf'),'1',True]:
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.parse(self.column('Off-Peak',[value]),self.column('Off-Peak',[0]))

    def test_allzero_unequal_coverage_is_ambiguous_in_either_order(self):
        first=self.column('Off-Peak',[0,0]);second=self.column('Off-Peak',[0,0]);second['data']=second['data'][1:]
        for pair in [(first,second),(second,first)]:
            with self.assertRaisesRegex(ValueError,'Ambiguous'):self.parse(*pair)
