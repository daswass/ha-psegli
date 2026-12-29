"""Ordinary primary-account credential flow, separate from interactive MFA.

No stealth setup, factor selection, code delivery or challenge-solving actions.
Uses the existing account's private storage state and stable user agent.
"""
import asyncio
from urllib.parse import urlparse, parse_qs
import json
from recovery_transaction import RecoveryTransaction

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


async def bootstrap_challenge(page):
    # A loading document's generic alert is not authentication UI. Explicit
    # visible OTP/factor/challenge controls still stop even on the bootstrap.
    return await visible(page, 'input[autocomplete="one-time-code"], input[name="credentials.passcode"], input[name="passcode"], [data-se="authenticator-verification"], [data-se="authenticator-enroll-list"], iframe[title*="challenge" i], iframe[src*="/bframe"]')


async def bind_controls(page, locators):
    """Pin actions to one inspected document, never locator re-resolution."""
    document = await page.evaluate_handle("document")
    handles = []
    try:
        if not identity_page(page.url):
            raise ValueError("Identity document changed")
        for locator in locators:
            handle = await locator.element_handle(timeout=1000)
            if handle is None or not await handle.evaluate("(element, document) => element.ownerDocument === document && element.isConnected", document):
                raise ValueError("Identity control document changed")
            handles.append(handle)
        return document, handles
    except BaseException:
        for handle in handles:
            await handle.dispose()
        await document.dispose()
        raise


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
    transaction = RecoveryTransaction(diagnostics, asyncio.get_running_loop().time() + timeout + 20)
    browser.transaction = transaction
    response_complete = asyncio.Event()
    credential_request = None
    credential_wire_allowed = False
    bound_document = None
    bound_handles = []
    guard_installed = False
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

    def request_finished(request):
        # Playwright emits requestfinished only after the response body finishes;
        # requestfailed/interrupted responses never complete this milestone.
        # Synchronous listener: no orphan response.finished() callback tasks.
        if credential_request is not None and request is credential_request:
            response_complete.set()
            diagnostics["credential_response_completed"] = True

    async def single_submit_guard(route):
        nonlocal credential_wire_allowed
        request = route.request
        # Some browser versions can replay a navigation POST after a connection
        # closes before headers. Enforce the same one-effect limit at the wire
        # boundary; never change headers/payload or bypass a provider challenge.
        bearing = False
        if submitted and request.method == "POST":
            try:
                raw = request.post_data or ""
                content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if raw and content_type not in ("application/json", "application/x-www-form-urlencoded"):
                    await route.abort()
                    return
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = parse_qs(raw)
                def contains(value):
                    if isinstance(value, dict):
                        return any(contains(v) for v in value.values())
                    if isinstance(value, list):
                        return any(contains(v) for v in value)
                    return isinstance(value, str) and value == browser.password
                bearing = bool(browser.password) and contains(body)
            except Exception:
                # Cannot classify a potentially credential-bearing IdP POST:
                # block rather than grant another unobservable effect.
                await route.abort()
                return
        if bearing:
            if not identity_page(request.url):
                await route.abort()
                return
            if credential_wire_allowed:
                diagnostics["credential_duplicate_blocked"] = True
                await route.abort()
                return
            credential_wire_allowed = True
            try:
                # Forward this SAME normal UI request unchanged using the
                # maintained Playwright route transport. Browser networking can
                # otherwise retry a POST below the request-event/route boundary.
                # Zero retries and zero followed redirects preserve one effect;
                # the browser receives the original response and owns any normal
                # subsequent navigation. No guessed endpoint or synthetic login.
                response = await route.fetch(max_retries=0, max_redirects=0, timeout=5000)
                if response.status in (307, 308):
                    # Browser redirects can bypass page routing and preserve the
                    # POST body. Do not expose a replay instruction to Chromium.
                    diagnostics["credential_duplicate_blocked"] = True
                    await route.abort()
                    return
                await route.fulfill(response=response)
            except Exception:
                # Lost response is uncertain, never permission to forward again.
                try:
                    await route.abort()
                except Exception:
                    pass  # Page/request may already have been closed; no retry.
            return
        await route.fallback()

    page.on("request", request_seen)
    page.on("requestfinished", request_finished)
    try:
        await page.route("**/*", single_submit_guard)
        guard_installed = True
        await page.goto(browser.login_page_url, wait_until="domcontentloaded", timeout=20000)
        deadline = asyncio.get_running_loop().time() + timeout
        transaction.deadline = deadline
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
            precredential_step = "account_location_inspection"
            if not submitted and account_bootstrap_page(page.url):
                if await transaction.observe(page, lambda: bootstrap_challenge(page),
                                             lambda url: account_bootstrap_page(url) or identity_page(url) or browser.is_account_dashboard(url)):
                    diagnostics["stage"] = "human_action_required"
                    return False
                # domcontentloaded need not include the page's JavaScript SSO
                # redirect. Observe only this exact known document, within the
                # existing deadline; no reload/navigation/credential retry.
                diagnostics["stage"] = "account_bootstrap_wait"
                await asyncio.sleep(0.2)
                continue
            if not identity_page(page.url):
                if browser.is_account_dashboard(page.url) or account_bootstrap_page(page.url):
                    continue
                diagnostics["stage"] = "unexpected_location"
                return False
            precredential_step = "human_action_inspection"
            if await transaction.observe(page, lambda: human_action(page),
                                         lambda url: identity_page(url) or account_bootstrap_page(url) or browser.is_account_dashboard(url)):
                diagnostics["stage"] = "human_action_required"
                return False
            if not identity_page(page.url):
                # A replaced allowlisted document must be classified afresh.
                continue
            if not submitted:
                precredential_step = "credential_form_inspection"
                username = page.locator('input[name="username"]:visible, input[type="email"]:visible').first
                password = page.locator('input[name="password"]:visible, input[type="password"]:visible').first
                button = page.get_by_role("button", name="LOG IN", exact=True)
                if await username.count() and await password.count() and await button.count() == 1:
                    precredential_step = "credential_fill"
                    bound_document, bound_handles = await bind_controls(page, (username, password, button))
                    username, password, button = bound_handles
                    if not identity_page(page.url):
                        raise ValueError("Identity document changed before filling")
                    await username.fill(browser.email)
                    if not identity_page(page.url):
                        raise ValueError("Identity document changed during filling")
                    await password.fill(browser.password)
                    # Provider-supported remember-device options are not guessed.
                    # Existing trusted cookies/local storage are loaded unchanged.
                    precredential_step = "human_action_inspection"
                    if await transaction.observe(page, lambda: human_action(page), identity_page):
                        diagnostics["stage"] = "human_action_required"
                        return False
                    precredential_step = "account_location_inspection"
                    if not identity_page(page.url):
                        if browser.is_account_dashboard(page.url):
                            continue
                        diagnostics["stage"] = "unexpected_location"
                        return False
                    submitted = True  # Never click a second time, even on timeout.
                    transaction.reserve_submission()
                    diagnostics["credential_clicks"] = 1
                    diagnostics["stage"] = "credential_completion_wait"
                    action = asyncio.create_task(button.click(timeout=5000))
                    try:
                        await asyncio.wait({action})
                        action.result()
                    except asyncio.CancelledError:
                        # Browser action may already have emitted its POST.
                        # Drain that SAME bounded action before releasing owner
                        # resources; never cancel-and-recreate a submit action.
                        while not action.done():
                            try:
                                await asyncio.wait({action})
                            except asyncio.CancelledError:
                                continue
                            except Exception:
                                break
                        if action.done() and not action.cancelled():
                            action.exception()  # Consume a possible driver error.
                        raise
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
        page.remove_listener("requestfinished", request_finished)
        if guard_installed:
            # This freshly owned ordinary-recovery page has only our page route.
            # Wait for its bounded forward/abort before browser cleanup; dropping
            # a live handler could let the original browser request continue.
            await page.unroute_all(behavior="wait")
        for handle in bound_handles:
            await handle.dispose()
        if bound_document is not None:
            await bound_document.dispose()
