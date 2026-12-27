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
