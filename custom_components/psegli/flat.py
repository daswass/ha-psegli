"""Conservative recognition of the evidenced flat-rate grid chart format."""
from collections import defaultdict
import math
import re

from .statistics import portal_timestamp

FLAT_METER = re.compile(r"^(Meter #[0-9]+)(g?) \(180\)$")


def flat_columns(series: list) -> list:
    """Resolve signed channel pairs before name indexing, never split net data.

    The empty matching g marker proves identity, not zero export. Unknown meter
    relationships and overlapping representations are rejected, not guessed.
    """
    # Classification is internal, never trusted from provider-controlled JSON.
    series = [{k: v for k, v in s.items() if k != "flat_direction"} for s in series]
    flat = [s for s in series if FLAT_METER.fullmatch(s.get("name") or "")]
    if not flat:
        return series
    # Base meter names are also legend/identity markers in TOU envelopes.
    # Only an explicit empty list proves no readings; null/missing/malformed
    # data must not be silently treated as harmless metadata. Keep markers in
    # the response so the existing TOU paired-column identity checks see them.
    has_tou_energy = any(
        ("Off-Peak" in (s.get("name") or "") or
         "On-Peak" in (s.get("name") or "")) and s.get("data") != []
        for s in series)
    if all(s.get("data") == [] for s in flat):
        if has_tou_energy:
            return series
    elif has_tou_energy:
        raise ValueError("Ambiguous mixed flat and TOU energy series")
    groups = defaultdict(list)
    for item in flat:
        if (item.get("type") != "column" or
                item.get("tooltip", {}).get("valueSuffix", "").strip() != "kWh"):
            raise ValueError("Flat energy requires column format and explicit kWh units")
        match = FLAT_METER.fullmatch(item["name"])
        groups[match[1]].append(item)
    result = [s for s in series if not FLAT_METER.fullmatch(s.get("name") or "")]
    if any(s.get("data") and (s.get("name", "").startswith("Meter") or
           s.get("tooltip", {}).get("valueSuffix", "").strip() == "kWh") for s in result):
        raise ValueError("Ambiguous additional energy series alongside flat channels")
    for meter, items in groups.items():
        marker = meter + "g (180)"
        usage_name = meter + " (180)"
        markers = [s for s in items if s["name"] == marker]
        channels = [s for s in items if s["name"] == usage_name]
        if (len(markers) != 1 or markers[0].get("data") != [] or
                len(channels) != 2 or any(not s.get("data") for s in channels)):
            raise ValueError("Flat energy requires two channels and one exact matching empty g marker")
        parsed = []
        for channel in channels:
            points = {}
            for point in channel["data"]:
                if not isinstance(point, dict) or "x" not in point or "y" not in point:
                    raise ValueError("Invalid flat hourly point structure")
                x, y = point["x"], point["y"]
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                       not math.isfinite(v) for v in (x, y)):
                    raise ValueError("Missing or invalid flat hourly energy")
                if x in points:
                    raise ValueError("Duplicate flat hourly point")
                stamp = portal_timestamp(x)
                if stamp.minute or stamp.second or stamp.microsecond:
                    raise ValueError("Non-hourly flat energy point")
                points[x] = y
            parsed.append(points)
        if parsed[0].keys() != parsed[1].keys():
            raise ValueError("Misaligned flat channel coverage")
        times = sorted(parsed[0])
        if any(b - a != 3600000 for a, b in zip(times, times[1:])):
            raise ValueError("Missing interior flat hourly coverage")
        candidates = [(a, b) for a, b in (parsed, parsed[::-1])
                      if all(v >= 0 for v in a.values()) and all(v <= 0 for v in b.values())]
        if len(candidates) != 1:
            raise ValueError("Ambiguous flat channel directions (including zero-only pairs)")
        usage, export = candidates[0]
        for name, points, direction in ((usage_name, usage, "usage"), (marker, export, "export")):
            result.append({"name": name, "type": "column", "flat_direction": direction,
                           "data": [{"x": x, "y": points[x]} for x in times]})
    return result
