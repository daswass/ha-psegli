"""Ordinary primary-account credential flow, separate from interactive MFA.

No stealth setup, factor selection, code delivery or challenge-solving actions.
Uses the existing account's private storage state and stable user agent.
"""
import asyncio
from urllib.parse import urlparse, parse_qs
import json

IDENTITY = "id.myaccount.psegliny.com"


def identity_page(url):
    u = urlparse(str(url))
    return (u.scheme == "https" and u.hostname == IDENTITY
            and u.port in (None, 443) and u.username is None)


def account_bootstrap_page(url):
    """Only the configured account login document may await its normal redirect."""
    u = urlparse(str(url))
    return (u.scheme == "https" and u.hostname == "myaccount.psegliny.com"
            and u.port in (None, 443) and u.username is None
            and u.path == "/user/login")


async def visible(page, selector):
    for item in await page.locator(selector).all():
        if await item.is_visible():
            return True
    return False


async def human_action(page):
    # Visible elements only: hidden OTP templates/passive CAPTCHA anchors are
    # not a challenge. Unknown pages/errors still stop without another action.
    return await visible(page, 'input[autocomplete="one-time-code"], input[name="credentials.passcode"], input[name="passcode"], [data-se="authenticator-verification"], [data-se="authenticator-enroll-list"], iframe[title*="challenge" i], iframe[src*="/bframe"], [role="alert"], .o-form-error-container')


def precredential_error_category(exc):
    """Private driver-text classification; export only a finite category.

    Never return/log exception names, text, URLs or DOM. Unrecognized driver
    versions/errors stay unknown inspection failures, not authentication facts.
    """
    if isinstance(exc, asyncio.TimeoutError):
        return "timeout"
    if type(exc).__module__.startswith("playwright."):
        if type(exc).__name__ == "TimeoutError":
            return "timeout"
        message = str(exc).lower()
        if "target page, context or browser has been closed" in message:
            return "page_closed"
        if "strict mode violation" in message:
            return "locator_ambiguity"
        if any(marker in message for marker in (
                "execution context was destroyed", "net::err_aborted",
                "navigation interrupted", "interrupted by another navigation")):
            return "navigation"
    return "inspection_exception"


async def primary_attempt(browser, timeout=40):
    """At most one normal LOG IN click; no factor UI is ever interacted with."""
    page = browser.page
    submitted = False
    diagnostics = {"stage": "account_login_navigation", "credential_clicks": 0,
                   "credential_post_observed": False, "credential_response_completed": False}
    browser.recovery_diagnostics = diagnostics
    response_complete = asyncio.Event()
    credential_request = None
    precredential_step = "initial_goto"

    def request_seen(request):
        nonlocal credential_request
        if not submitted or credential_request is not None:
            return
        if request.method != "POST" or not identity_page(request.url):
            return
        # Correlate the actual credential-bearing request emitted by the normal
        # UI, without assuming an undocumented endpoint or logging its payload.
        # Form/JSON only; unknown encodings fail closed. No provider API calls.
        try:
            raw = request.post_data or ""
            try:
                body = json.loads(raw)
            except ValueError:
                body = parse_qs(raw)
            def values(item):
                if isinstance(item, dict):
                    return [v for child in item.values() for v in values(child)]
                if isinstance(item, list):
                    return [v for child in item for v in values(child)]
                return [item] if isinstance(item, str) else []
            submitted_values = values(body)
            if browser.password and browser.password in submitted_values:
                credential_request = request
                diagnostics["credential_post_observed"] = True
        except Exception:
            pass

    async def response_seen(response):
        # Only the exact request observed carrying the password may complete.
        if credential_request is not None and response.request is credential_request:
            try:
                await response.finished()
                response_complete.set()
                diagnostics["credential_response_completed"] = True
            except Exception:
                pass

    page.on("request", request_seen)
    page.on("response", response_seen)
    try:
        await page.goto(browser.login_page_url, wait_until="domcontentloaded", timeout=20000)
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            precredential_step = "account_location_inspection"
            if browser.is_account_dashboard(page.url):
                if submitted and not response_complete.is_set():
                    await asyncio.sleep(0.2)
                    continue
                diagnostics["stage"] = "energy_redirect"
                precredential_step = None
                await page.goto(browser.mysmartenergy_redirect, wait_until="domcontentloaded", timeout=20000)
                verified = await browser.wait_for_verified_dashboard(timeout=15)
                diagnostics["stage"] = "verified" if verified else "protected_data_unavailable"
                return verified
            precredential_step = "human_action_inspection"
            if await human_action(page):
                diagnostics["stage"] = "human_action_required"
                return False
            precredential_step = "account_location_inspection"
            if not submitted and account_bootstrap_page(page.url):
                # domcontentloaded need not include the page's JavaScript SSO
                # redirect. Observe only this exact known document, within the
                # existing deadline; no reload/navigation/credential retry.
                diagnostics["stage"] = "account_bootstrap_wait"
                await asyncio.sleep(0.2)
                continue
            if not identity_page(page.url):
                diagnostics["stage"] = "unexpected_location"
                return False
            if not submitted:
                precredential_step = "credential_form_inspection"
                username = page.locator('input[name="username"]:visible, input[type="email"]:visible').first
                password = page.locator('input[name="password"]:visible, input[type="password"]:visible').first
                button = page.get_by_role("button", name="LOG IN", exact=True)
                if await username.count() and await password.count() and await button.count() == 1:
                    precredential_step = "credential_fill"
                    await username.fill(browser.email)
                    await password.fill(browser.password)
                    # Provider-supported remember-device options are not guessed.
                    # Existing trusted cookies/local storage are loaded unchanged.
                    precredential_step = "human_action_inspection"
                    if await human_action(page):
                        diagnostics["stage"] = "human_action_required"
                        return False
                    precredential_step = "account_location_inspection"
                    if not identity_page(page.url):
                        diagnostics["stage"] = "unexpected_location"
                        return False
                    submitted = True  # Never click a second time, even on timeout.
                    diagnostics["credential_clicks"] = 1
                    diagnostics["stage"] = "credential_completion_wait"
                    await button.click(timeout=5000)
            await asyncio.sleep(0.2)
        diagnostics["stage"] = "authentication_incomplete" if submitted else "login_readiness_timeout"
        return False
    except Exception as exc:
        # Evidence only. No retry, settling, continuation, credential action or
        # gate change after an uncertain DOM/navigation operation. Cancellation
        # is a BaseException and retains the existing propagation/cleanup path.
        if not submitted and precredential_step is not None:
            diagnostics["precredential_step"] = precredential_step
            diagnostics["precredential_error"] = precredential_error_category(exc)
        raise
    finally:
        page.remove_listener("request", request_seen)
        page.remove_listener("response", response_seen)
