"""PSEG Long Island client."""
from collections import defaultdict
import json
import logging
import math
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional, List
from email.message import Message
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urlparse
from http.cookies import SimpleCookie
from requests.cookies import create_cookie, MockRequest, MockResponse

import requests
from bs4 import BeautifulSoup

from .const import ATTR_COMPARISON, ATTR_DESCRIPTION, ATTR_LAST_UPDATE
from .exceptions import InvalidAuth
from .statistics import portal_timestamp
from .flat import flat_columns
from .session import async_session_job

_LOGGER = logging.getLogger(__name__)


class _CookieScopes(CookieJar):
    """Observe standard-parser deletion scopes as well as live cookies."""

    def __init__(self, policy):
        super().__init__(policy)
        self.deleted = []

    def clear(self, domain=None, path=None, name=None):
        # CookieJar.make_cookies calls clear for expired Set-Cookie records
        # instead of returning them. Preserve the fully resolved scope only.
        if domain is not None and path is not None and name is not None:
            self.deleted.append((domain, path, name))
        super().clear(domain, path, name)


def _meter_columns(series: list) -> list:
    """Resolve the portal's two chart formats before indexing by series name."""
    series = flat_columns(series)
    measured = {s.get("name") for s in series
                if s.get("type") == "areaspline" and s.get("data")}
    markers = set()
    columns = defaultdict(list)
    result = []
    for item in series:
        name = item.get("name") or ""
        if item.get("type") != "column":
            result.append(item)
        elif name in measured:
            # Older charts include a same-name overlay for an areaspline.
            continue
        elif not item.get("data"):
            markers.add(name)
        elif name.endswith((" - Off-Peak", " - On-Peak")):
            columns[name].append(item)
        else:
            result.append(item)

    # New bidirectional charts leave the generation meter empty and put
    # both signed channels under the consumption meter's tariff label.
    pairs = {}
    for name, group in columns.items():
        if len(group) == 1:
            result.extend(group)
            continue
        meter, tariff = name.rsplit(" - ", 1)
        match = re.fullmatch(r"(Meter #\d+)( .*)?", meter)
        if not match or len(group) != 2:
            raise ValueError(f"Ambiguous meter columns for {name}")
        generation = match[1] + "g" + (match[2] or "")
        export_name = f"{generation} - {tariff}"
        if export_name in columns or export_name in measured:
            raise ValueError(f"Cannot identify generation column for {name}")
        missing_generation_marker = generation not in markers

        channels = []
        for item in group:
            points = {}
            for point in item["data"]:
                if not isinstance(point, dict) or "x" not in point or "y" not in point:
                    raise ValueError(f"Invalid hourly point in {name}")
                if point["x"] in points:
                    raise ValueError(f"Duplicate hour in {name}")
                x, y = point["x"], point["y"]
                if (isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
                        or y is not None and (isinstance(y, bool) or not isinstance(y, (int, float)) or not math.isfinite(y))):
                    raise ValueError("Invalid numeric hourly energy point")
                points[x] = y
            channels.append(points)
        if missing_generation_marker:
            # Do not infer a pair when the payload advertises a different
            # generation meter. Only allow the genuinely markerless format.
            has_generation_marker = any(
                re.fullmatch(r"Meter #\d+g(?: .*)?", marker)
                for marker in markers
            )
            is_rate_194 = bool(re.fullmatch(r"Meter #\d+ \(194\)", meter))
            zero_only = [
                all(v is None or v == 0 for v in ch.values())
                for ch in channels
            ]
            positive_only = [
                all(v is None or v >= 0 for v in ch.values())
                and any(v is not None and v > 0 for v in ch.values())
                for ch in channels
            ]
            valid_usage_pair = (
                (positive_only[0] and zero_only[1])
                or (positive_only[1] and zero_only[0])
            )
            if has_generation_marker or not (is_rate_194 and valid_usage_pair):
                raise ValueError(f"Cannot identify generation column for {name}")
        if (channels[0].keys() != channels[1].keys()
                and all(v is None or v == 0 for channel in channels for v in channel.values())):
            raise ValueError("Ambiguous zero-only channels with different coverage")
        # Infer direction across the entire series, independent of order.
        # If both channels are all zero they are interchangeable.
        for usage, export in (channels, channels[::-1]):
            if (all(v is None or v >= 0 for v in usage.values())
                    and all(v is None or v <= 0 for v in export.values())):
                break
        else:
            raise ValueError(f"Conflicting energy directions for {name}")
        # The portal can start the export channel later than usage. Preserve
        # its actual support; never manufacture pre-coverage export zeroes.
        if not export.keys() <= usage.keys() or any(
            (usage[x] is None) != (export[x] is None) for x in export
        ):
            raise ValueError(f"Misaligned meter columns for {name}")
        pairs[meter, tariff] = (usage, export, export_name)

    # Each direction must cover a contiguous hourly interval independently.
    # A later export start is not proof that earlier exports were zero; an
    # interior gap remains an error, even if import readings cover that hour.
    coverage = defaultdict(set)
    for (meter, _), (usage, export, _) in pairs.items():
        coverage[meter, 0].update(usage)
        coverage[meter, 1].update(export)
    for timestamps in coverage.values():
        ordered = sorted(timestamps)
        if any(b - a != 3600000 for a, b in zip(ordered, ordered[1:])):
            raise ValueError("Missing interior hourly energy coverage")

    for (meter, tariff), (usage, export, export_name) in pairs.items():
        other = "Off-Peak" if tariff == "On-Peak" else "On-Peak"
        sibling = pairs.get((meter, other))
        for direction, (label, points) in enumerate(((f"{meter} - {tariff}", usage), (export_name, export))):
            for x, value in points.items():
                if value is None and (not sibling or sibling[direction].get(x) is None):
                    raise ValueError("Missing hourly energy in both tariffs")
            # Only a matching reading in this direction's opposite tariff
            # establishes an inactive tariff hour. Missing support stays absent.
            result.append({"name": label, "type": "column", "data": [
                {"x": x, "y": 0 if y is None else y} for x, y in points.items()
            ]})
    return result


class PSEGLIClient:
    """PSEG Long Island API client."""

    def __init__(self, cookie: str) -> None:
        """Initialize the client."""
        self.cookie = cookie
        self.session = requests.Session()
        self.session.headers.update({
            "Referer": "https://mysmartenergy.psegliny.com/Dashboard",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Accept-Language": "en-US,en;q=0.8",
            "X-Requested-With": "XMLHttpRequest",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Ch-Ua": '"Not)A;Brand";v="8", "Chromium";v="138", "Brave";v="138"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"macOS"',
            "Sec-Gpc": "1"
        })

        self._bootstrap_names = set()
        self.session.hooks["response"].append(self._reconcile_bootstrap)
        self.update_cookie(cookie)

    def update_cookie(self, new_cookie: str) -> None:
        """Update the cookie in this client instance."""
        self.session.cookies.clear()
        parsed = SimpleCookie()
        parsed.load(new_cookie)
        self._bootstrap_names = set(parsed)
        for name, item in parsed.items():
            self.session.cookies.set_cookie(create_cookie(name, item.value,
                domain="mysmartenergy.psegliny.com", path="/", secure=True))
        self.cookie = new_cookie

    def _reconcile_bootstrap(self, response, **kwargs):
        """Remove only raw-header bootstrap cookies when Set-Cookie replaces them.

        Parse raw headers too: CookieJar omits deletion cookies from response.cookies.
        Requests itself retains all subsequent domain/path/expiry semantics.
        """
        host = urlparse(response.url).hostname
        if host != "mysmartenergy.psegliny.com":
            return response
        raw = getattr(response.raw, "headers", None)
        headers = raw.getlist("Set-Cookie") if raw is not None else []
        message = Message()
        for header in headers:
            message.add_header("Set-Cookie", header)
        request = MockRequest(requests.Request("GET", response.url).prepare())
        policy = DefaultCookiePolicy()
        jar = _CookieScopes(policy)
        # Let the same standard parser used by requests derive default paths,
        # domain/host-only scope and expiry/deletion semantics.
        cookies = jar.make_cookies(MockResponse(message), request)
        scopes = [(c.domain, c.path, c.name) for c in cookies if policy.set_ok(c, request)]
        for domain, path, name in scopes + jar.deleted:
            if (name in self._bootstrap_names and path == "/"
                    and domain.lstrip(".") in {host, "psegliny.com"}):
                try:
                    self.session.cookies.clear(host, "/", name)
                except KeyError:
                    pass
                self._bootstrap_names.discard(name)
        return response

    def export_session(self):
        """JSON-safe scoped cookie state for HA private config-entry storage."""
        return [dict(name=c.name, value=c.value, domain=c.domain, path=c.path,
                     secure=c.secure, expires=c.expires, rest=c._rest,
                     domain_specified=c.domain_specified,
                     domain_initial_dot=c.domain_initial_dot)
                for c in self.session.cookies]

    def restore_session(self, state):
        self.session.cookies.clear()
        self._bootstrap_names.clear()
        for item in state:
            c = create_cookie(**{k:v for k,v in item.items()
                                if k not in {"domain_specified", "domain_initial_dot"}})
            c.domain_specified = item.get("domain_specified", True)
            c.domain_initial_dot = item.get("domain_initial_dot", False)
            host = "mysmartenergy.psegliny.com"
            domain = c.domain.lstrip(".")
            if domain not in {host, "psegliny.com"}:
                continue
            self.session.cookies.set_cookie(c)

    def _test_connection_sync(self) -> bool:
        """Test the connection to PSEG (synchronous)."""
        try:
            response = self.session.get("https://mysmartenergy.psegliny.com/Dashboard", timeout=30)
            response.raise_for_status()

            # Check if we're redirected to login page
            if self._is_logged_out(response):
                _LOGGER.error("Cookie rejected - redirected to login page")
                raise InvalidAuth("Cookie rejected - redirected to login page")

            token = BeautifulSoup(response.text, "html.parser").find(
                "input", attrs={"name": "__RequestVerificationToken"})
            if token is None or not token.get("value"):
                raise InvalidAuth("Dashboard verification token missing")

            _LOGGER.debug("PSEG connection test successful")
            return True
        except requests.exceptions.RequestException as err:
            _LOGGER.error("Failed to connect to PSEG: %s", err)
            raise ConnectionError("PSEG connection failed") from err

    @staticmethod
    def _is_logged_out(response: requests.Response) -> bool:
        """Return True if MyMeter answered with its login page instead of the dashboard.

        Because of the X-Requested-With header, MyMeter answers an expired session with
        HTTP 200 and an AJAX redirect ({"AjaxResults":[{"Action":"Redirect","Value":"/"}]})
        instead of an HTTP redirect. Without that header it redirects to the site root,
        which shows the login form.
        """
        if "login" in response.url.lower() or "signin" in response.url.lower():
            return True
        if not urlparse(response.url).path.startswith("/Dashboard"):
            return True
        if "text/html" not in response.headers.get("Content-Type", ""):
            try:
                results = json.loads(response.text).get("AjaxResults") or []
            except (ValueError, AttributeError):
                return True
            return any(result.get("Action") == "Redirect" for result in results)
        return 'name="LoginEmail"' in response.text

    async def test_connection(self) -> bool:
        """Test the connection to PSEG (async wrapper)."""
        return await async_session_job(self._test_connection_sync)

    def _get_dashboard_page(self) -> tuple[str, str]:
        """Get the Dashboard page and extract RequestVerificationToken."""
        dashboard_response = self.session.get("https://mysmartenergy.psegliny.com/Dashboard", timeout=30)
        dashboard_response.raise_for_status()
        if self._is_logged_out(dashboard_response):
            raise InvalidAuth("Dashboard session rejected")
        token = BeautifulSoup(dashboard_response.text, "html.parser").find(
            "input", attrs={"name": "__RequestVerificationToken"})
        if token is None or not token.get("value"):
            raise InvalidAuth("Dashboard verification token missing")
        request_token = token["value"]

        return dashboard_response.text, request_token

    def _setup_chart_context(self, request_token: str, start_date: datetime, end_date: datetime) -> None:
        """Set up the Chart context with hourly granularity."""
        chart_setup_url = "https://mysmartenergy.psegliny.com/Dashboard/Chart"
        chart_setup_data = {
            "__RequestVerificationToken": request_token,
            "UsageInterval": "5",  # 5 = Hourly granularity
            "UsageType": "1",
            "jsTargetName": "StorageType",
            "EnableHoverChart": "true",
            "Start": start_date.strftime("%Y-%m-%d"),
            "End": end_date.strftime("%Y-%m-%d"),
            "IsRangeOpen": "False",
            "MaintainMaxDate": "false",
            "SelectedViaDateRange": "True",
            "ChartComparison": "1",
            "ChartComparison2": "0",
            "ChartComparison3": "0",
            "ChartComparison4": "0"
        }

        _LOGGER.debug("Making Chart/ setup request with hourly granularity (start: %s, end: %s)",
                    start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d"))

        chart_setup_response = self.session.post(chart_setup_url, data=chart_setup_data, timeout=30)
        chart_setup_response.raise_for_status()

        # Check for redirect response in Chart/ request - if it redirects, the request failed
        try:
            chart_setup_json = json.loads(chart_setup_response.text)
            if "AjaxResults" in chart_setup_json and chart_setup_json["AjaxResults"]:
                for result in chart_setup_json["AjaxResults"]:
                    if result.get("Action") == "Redirect":
                        _LOGGER.error("Chart setup request FAILED - redirected to: %s", result.get('Value'))
                        _LOGGER.error("This means the hourly context was not set - cannot proceed to get hourly data")
                        raise InvalidAuth("Chart setup request failed - hourly context not established")
        except json.JSONDecodeError:
            _LOGGER.error("Chart setup response is not JSON - request failed")
            raise InvalidAuth("Chart setup response is not JSON - request failed")

    def _get_chart_data(self) -> dict[str, Any]:
        """Get the actual chart data from PSEG."""
        chart_data_url = "https://mysmartenergy.psegliny.com/Dashboard/ChartData"
        chart_data_params = {
            "_": int(datetime.now().timestamp() * 1000)  # Cache buster
        }

        _LOGGER.debug("Making ChartData/ request to get hourly data")
        chart_response = self.session.get(chart_data_url, params=chart_data_params, timeout=30)
        chart_response.raise_for_status()

        # Debug: Log the response content
        _LOGGER.debug("ChartData response status: %s", chart_response.status_code)

        chart_data = json.loads(chart_response.text)
        return chart_data

    def _get_usage_data_sync(self, start_date: Optional[datetime] = None, end_date: Optional[datetime] = None, days_back: int = 0) -> Dict[str, Any]:
        """Get usage data from PSEG (synchronous)."""
        try:
            # First check if our cookie is still valid
            self._test_connection_sync()

            if start_date is None and end_date is None:
                from .statistics import LOCAL_TIME
                end_date = datetime.now(LOCAL_TIME)
                start_date = end_date - timedelta(days=days_back or 1)
            elif start_date is None or end_date is None:
                raise ValueError("Both start_date and end_date are required")
            if start_date.date() > end_date.date():
                raise ValueError("Start date is after end date")

            _LOGGER.debug("Date calculation: days_back=%d, start_date=%s, end_date=%s",
                        days_back, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d"))

            # Step 1: Get Dashboard page and extract token
            _, request_token = self._get_dashboard_page()

            # Step 2: Set up Chart context
            self._setup_chart_context(request_token, start_date, end_date)

            # Step 3: Get actual chart data
            chart_data = self._get_chart_data()

            # Create a minimal widget data structure since we're not fetching it
            widget_data = {"AjaxResults": []}

            return self._parse_data(widget_data, chart_data)

        except requests.exceptions.RequestException as err:
            _LOGGER.error("Failed to get usage data: %s", err)
            raise ConnectionError("PSEG usage request failed") from err
        except json.JSONDecodeError as err:
            _LOGGER.error("Failed to parse JSON response: %s", err)
            # This usually indicates an expired cookie (server returns HTML login page instead of JSON)
            _LOGGER.error("This error typically indicates an expired authentication cookie. Please update your cookie in the PSEG integration configuration.")
            raise InvalidAuth("Authentication cookie has expired - please update your cookie") from err

    async def get_usage_data(self, start_date: Optional[datetime] = None, end_date: Optional[datetime] = None, days_back: int = 0) -> Dict[str, Any]:
        """Get usage data from PSEG (async wrapper)."""
        return await async_session_job(self._get_usage_data_sync, start_date, end_date, days_back)

    def _parse_data(self, widget_data: Dict[str, Any], chart_data: Dict[str, Any]) -> Dict[str, Any]:
        """Parse the widget and chart data."""
        result = {
            "widgets": {},
            "chart_data": {},
            "last_update": datetime.now().isoformat()
        }

        # Parse widget data
        for result_item in widget_data.get("AjaxResults", []):
            if result_item.get("Action") == "Prepend" and "usageWidget" in result_item.get("Value", ""):
                html_content = result_item.get("Value", "")
                soup = BeautifulSoup(html_content, "html.parser")

                usage_widgets = soup.find_all("div", class_="usageWidget")
                for widget in usage_widgets:
                    usage_h2 = widget.find("h2")
                    if usage_h2:
                        usage_value = usage_h2.get_text(strip=True)

                        description_div = widget.find("div", class_="widgetDescription")
                        description = description_div.get_text(strip=True) if description_div else ""

                        range_alert = widget.find("div", class_="rangeAlert")
                        comparison = range_alert.get_text(strip=True) if range_alert else ""

                        # Extract numeric value
                        try:
                            numeric_value = float(usage_value.replace("kWh", "").strip())
                        except ValueError:
                            numeric_value = 0.0

                        result["widgets"][description] = {
                            "value": numeric_value,
                            "raw_value": usage_value,
                            "description": description,
                            "comparison": comparison,
                        }

        # Parse chart data
        if "Data" in chart_data and "series" in chart_data["Data"]:
            for series in _meter_columns(chart_data["Data"]["series"]):
                series_name = series.get("name", "Unknown")
                data_points = series.get("data", [])

                _LOGGER.debug("Processing series: %s with %d data points", series_name, len(data_points))

                valid_points = []
                for i, point in enumerate(data_points):
                    if isinstance(point, dict) and "x" in point and "y" in point:
                        # Object format: hourly data with proper structure
                        value = point["y"]
                        if value is None:
                            raise ValueError("Missing hourly energy; refusing to replace it with zero")
                        local_time = portal_timestamp(point["x"])
                        valid_points.append({
                            "timestamp": local_time,
                            "value": value
                        })
                        _LOGGER.debug("Point %d: timestamp=%s, value=%s", i, local_time, value)
                    elif isinstance(point, list) and len(point) >= 2:
                        # Array format: appears to be daily summaries, not hourly data
                        # Skip this format when we're looking for hourly consumption data
                        continue

                if valid_points:
                    latest_point = max(valid_points, key=lambda x: x["timestamp"])
                    values = [p["value"] for p in valid_points]

                    # Debug logging
                    _LOGGER.debug("Series %s: %d valid points, values: %s",
                                 series_name, len(valid_points), values[:5])

                    result["chart_data"][series_name] = {
                        "flat_direction": series.get("flat_direction"),
                        "latest_value": latest_point["value"],
                        "latest_timestamp": latest_point["timestamp"].isoformat(),
                        "min_value": min(values) if values else 0,
                        "max_value": max(values) if values else 0,
                        "avg_value": sum(values) / len(values) if values else 0,
                        "data_points": len(valid_points),
                        "valid_points": valid_points  # Include the actual data points
                    }

        return result


