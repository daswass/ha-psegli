"""Explicit, single-attempt MyMeter verification. No SSO, OTP, or challenge bypass."""
import asyncio
import hashlib
import math
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

ORIGIN = "https://mysmartenergy.psegliny.com"


def trusted(url, path):
    u = urlparse(str(url))
    return (u.scheme == "https" and u.hostname == "mysmartenergy.psegliny.com"
            and u.port in (None, 443) and u.username is None and u.path == path)


def chart_valid(data):
    if not isinstance(data, dict) or data.get("AjaxResults"):
        return False
    content = data.get("Data")
    series = content.get("series") if isinstance(content, dict) else None
    if not isinstance(series, list):
        return False
    # Require actual numeric observations, not a dashboard shell or empty series.
    def numeric(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return any(isinstance(s, dict) and s.get("type") in ("areaspline", "column")
               and re.fullmatch(r"Meter(?: #\d+g?(?: \(\d+\))?)?(?: - (?:Off-Peak|On-Peak))?", s.get("name", ""))
               and isinstance(s.get("data"), list)
               and any(isinstance(p, dict) and numeric(p.get("x"))
                       and 946684800000 <= p["x"] <= 4102444800000
                       and numeric(p.get("y")) for p in s["data"]) for s in series)


class DirectVerifier:
    def __init__(self, root=Path("/data/direct-verification")):
        self.root = Path(root)

    def profile_path(self, username):
        return self.root / hashlib.sha256(username.strip().lower().encode()).hexdigest()

    async def visible(self, page, selector):
        for item in await page.locator(selector).all():
            if await item.is_visible():
                return True
        return False

    async def evidence(self, page):
        return {
            "challenge_visible": await self.visible(page, 'iframe[title*="challenge" i], iframe[src*="/recaptcha/api2/bframe"], iframe[src*="/recaptcha/enterprise/bframe"], iframe[title*="captcha" i]:not([title="reCAPTCHA"]):not([src*="/anchor"])'),
            "mfa_visible": await self.visible(page, 'input[autocomplete="one-time-code"], input[name="passcode"], input[name="SecretAnswer"], #SecretQuestionModal.show'),
            "login_error_visible": await self.visible(page, '[data-valmsg-for="LoginErrorMessage"].field-validation-error'),
            "password_setup_visible": await self.visible(page, '#ResetPasswordConfirmForm, #PasswordExpiredForm'),
        }

    async def protected(self, context):
        self.protected_reason = "protected_transport"
        try:
            r = await context.request.get(ORIGIN + "/Dashboard/ChartData",
                                          params={"_": int(time.time() * 1000)},
                                          headers={"X-Requested-With": "XMLHttpRequest", "Cache-Control": "no-cache"},
                                          timeout=15000)
            if r.status != 200:
                self.protected_reason = "protected_status"
                return False
            if not trusted(r.url, "/Dashboard/ChartData"):
                self.protected_reason = "protected_untrusted"
                return False
            self.protected_reason = "protected_json"
            data = await r.json()
            self.protected_reason = "protected_schema"
            if not chart_valid(data):
                return False
            self.protected_reason = "verified"
            return True
        except Exception:
            return False

    async def attempt(self, page, context, username, password, timeout=35):
        diagnostics = {"credential_clicks": 0, "login_post_observed": False,
                       "login_response_observed": False, "protected_data_verified": False,
                       "mfa_requests": 0, "mode": "direct_usage_verification"}
        def request_seen(request):
            if request.method == "POST" and trusted(request.url, "/Home/Login"):
                diagnostics["login_post_observed"] = True
        def response_seen(response):
            if response.request.method == "POST" and trusted(response.url, "/Home/Login"):
                diagnostics["login_response_observed"] = True
        page.on("request", request_seen)
        page.on("response", response_seen)
        def result(status):
            return {"success": status in ("verified", "saved_session_verified"), "status": status, "diagnostics": diagnostics}
        try:
            await page.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=15000)
            if not trusted(page.url, "/") and not trusted(page.url, "/Dashboard"):
                return result("unexpected_location")
            if trusted(page.url, "/Dashboard"):
                diagnostics["protected_data_verified"] = await self.protected(context)
                return result("saved_session_verified" if diagnostics["protected_data_verified"] else "protected_data_unavailable")
            initial = await self.evidence(page)
            diagnostics.update(initial)
            if initial["login_error_visible"]:
                return result("credentials_rejected")
            if any(initial.values()):
                return result("human_action_required")
            await page.locator("#LoginEmail").fill(username)
            await page.locator("#LoginPassword").fill(password)
            await page.locator("#RememberMe").check()
            # Ordinary UI only. Never invoke reCAPTCHA callbacks or submit the form in JS.
            diagnostics["credential_clicks"] = 1
            await page.get_by_role("button", name="Login", exact=True).click(timeout=5000)
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                e = await self.evidence(page)
                diagnostics.update(e)
                if e["challenge_visible"] or e["mfa_visible"] or e["password_setup_visible"]:
                    return result("human_action_required")
                if e["login_error_visible"]:
                    return result("credentials_rejected")
                if trusted(page.url, "/Dashboard") and diagnostics["login_response_observed"]:
                    diagnostics["protected_data_verified"] = await self.protected(context)
                    return result("verified" if diagnostics["protected_data_verified"] else "protected_data_unavailable")
                if not trusted(page.url, "/") and not trusted(page.url, "/Dashboard"):
                    return result("human_action_required")
                await asyncio.sleep(0.2)
            return result("submission_incomplete" if not diagnostics["login_response_observed"] else "authentication_incomplete")
        finally:
            page.remove_listener("request", request_seen)
            page.remove_listener("response", response_seen)

    async def run(self, username, password):
        # Import locally so offline fixtures do not need a browser installation.
        from playwright.async_api import async_playwright
        if self.root.is_symlink():
            return {"success": False, "status": "unsafe_profile_directory"}
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        path = self.profile_path(username)
        if path.is_symlink():
            return {"success": False, "status": "unsafe_profile_directory"}
        context = None
        playwright = None
        manager = async_playwright()
        try:
            playwright = await asyncio.wait_for(manager.start(), timeout=10)
            context = await asyncio.wait_for(
                playwright.chromium.launch_persistent_context(str(path), headless=True), timeout=20)
            page = context.pages[0] if context.pages else await asyncio.wait_for(context.new_page(), timeout=5)
            return await asyncio.wait_for(self.attempt(page, context, username, password), timeout=65)
        except Exception:
            return {"success": False, "status": "verification_error"}
        finally:
            # Independent bounded shutdown; no unbounded manager __aexit__.
            cancelled = False
            for resource, method in [(context, "close"), (playwright, "stop")]:
                if resource is not None:
                    try:
                        await asyncio.wait_for(getattr(resource, method)(), timeout=5)
                    except asyncio.CancelledError:
                        cancelled = True
                    except Exception:
                        pass
            if cancelled:
                raise asyncio.CancelledError()
