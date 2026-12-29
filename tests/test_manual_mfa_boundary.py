"""Offline DOM/wire doubles exercise the real manual login, never a provider."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addons/psegli-automation"))
stub = types.ModuleType("playwright.async_api")
for name in ("async_playwright", "Browser", "Page", "BrowserContext"):
    setattr(stub, name, MagicMock())
with patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"), "playwright.async_api": stub}):
    spec = importlib.util.spec_from_file_location("manual_browser", ROOT / "addons/psegli-automation/auto_login.py")
    browser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(browser)

IDP = "https://id.myaccount.psegliny.com/oauth2/auth"
ACCOUNT = "https://myaccount.psegliny.com/dashboards"


class Element:
    def __init__(self, page, kind, label="", visible=True):
        self.page, self.kind, self.label, self.visible = page, kind, label, visible

    async def is_visible(self):
        if self.page.redirect_at == "visibility" and self.kind == "factor":
            self.page.url = ACCOUNT
        return self.visible

    async def text_content(self):
        return self.label

    async def click(self):
        self.page.events.append(self.kind)
        if self.kind == "login":
            self.page.submitted = True
        if self.kind == "factor":
            self.page.factor_selected = True
            if self.page.redirect_at == "factor":
                self.page.url = ACCOUNT
        if self.kind == "send":
            self.page.sent = True
            if self.page.redirect_at == "send":
                self.page.url = ACCOUNT
            if self.page.scenario == "uncertain_send":
                raise TimeoutError("fixture private provider detail")
        if self.kind == "verify":
            self.page.url = ACCOUNT

    async def fill(self, value):
        self.page.events.append(self.kind + "_fill")


class DOMPage:
    def __init__(self, scenario, redirect_at=None):
        self.url = IDP
        self.scenario, self.redirect_at = scenario, redirect_at
        self.events = []
        self.submitted = self.factor_selected = self.sent = False
        self.mouse = types.SimpleNamespace(wheel=AsyncMock())
        self.main_frame = self
        self.frames = [self]

    def set_default_timeout(self, timeout):
        pass

    async def goto(self, url, **kwargs):
        if "RedirectMDMWidget" in url:
            self.events.append("energy_navigation")
            self.url = "https://mysmartenergy.psegliny.com/Dashboard"

    async def wait_for_load_state(self, *args, **kwargs):
        pass

    async def wait_for_url(self, predicate, **kwargs):
        if not predicate(self.url):
            raise TimeoutError()

    async def content(self):
        if self.scenario == "redirect":
            # Exactly the reported race: cached IdP URL, then settled account DOM.
            self.url = ACCOUNT
        if self.scenario == "untrusted":
            self.url = "https://id.myaccount.psegliny.com.evil.invalid/oauth2"
        return '<html>multi-factor verification code<script>mfa authenticate</script><a>Email Us Opens in new window</a></html>'

    async def wait_for_selector(self, selector, **kwargs):
        if selector == "#login":
            return Element(self, "entry")
        if "LOG IN" in selector:
            return Element(self, "login")
        return await self.query_selector(selector)

    async def query_selector(self, selector):
        if not self.submitted:
            if "password" in selector:
                return Element(self, "password")
            if "username" in selector:
                return Element(self, "username")
            return None
        if self.scenario == "captcha" and ("captcha" in selector or "Verify you are human" in selector):
            return Element(self, "captcha")
        # Old broad selector matches the real footer; new exact/scoped controls do not.
        if selector == 'a:has-text("Email")':
            return Element(self, "footer", "Email Us Opens in new window")
        if self.scenario in {"mfa", "hidden", "captcha", "uncertain_send", "already_sent"}:
            if self.scenario == "already_sent":
                self.sent = True
            if ("email-authenticator" in selector or ':text-is("Email")' in selector):
                if not self.factor_selected:
                    return Element(self, "factor", "Email", self.scenario != "hidden")
            if "Receive a code via email" in selector and self.factor_selected and not self.sent:
                return Element(self, "send", "Receive a code via email")
            if 'input[name="answer"]' in selector and self.sent:
                return Element(self, "otp")
            if ':text-is("Verify")' in selector and self.sent:
                return Element(self, "verify")
        return None

    def locator(self, selector):
        if selector == 'input[name="__RequestVerificationToken"]':
            return types.SimpleNamespace(first=types.SimpleNamespace(
                count=AsyncMock(return_value=1), input_value=AsyncMock(return_value="fixture-token")))
        return types.SimpleNamespace(evaluate_all=AsyncMock(return_value=["LOG OUT", "Email Us"]))


class ManualMFABoundary(unittest.IsolatedAsyncioTestCase):
    async def run_flow(self, scenario, redirect_at=None, code=None):
        client = browser.PSEGAutoLogin("fixture@example.invalid", "fixture-password", mfa_method="email", mfa_code=code)
        page = DOMPage(scenario, redirect_at)
        client.page = page
        async def storage_state():
            page.events.append("capture_storage")
            return {"cookies": [{"name": "MM_SID", "value": "fixture-cookie"}], "origins": []}
        client.context = types.SimpleNamespace(
            cookies=AsyncMock(return_value=[{"name": "MM_SID", "value": "fixture-cookie"}]),
            storage_state=storage_state,
            request=types.SimpleNamespace(get=AsyncMock(return_value=types.SimpleNamespace(
                status=200, url="https://mysmartenergy.psegliny.com/Dashboard/ChartData",
                json=AsyncMock(return_value={"Data": {"series": [{"name": "Meter #123 - Off-Peak",
                    "type": "column", "data": [{"x": 1738670400000, "y": 1}]}]}})))))
        # Real readiness, capture and private persistence; no mocked final result.
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            client.state_path = Path(tmp) / "sessions/state.json"
            with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
                result = await client.simulate_realistic_browsing()
        return client, page, result

    async def test_settled_redirect_continues_energy_without_footer_click_or_mfa(self):
        client, page, result = await self.run_flow("redirect")
        self.assertIs(result, True)
        self.assertIn("energy_navigation", page.events)
        self.assertNotIn("footer", page.events)
        self.assertEqual(page.events.count("capture_storage"), 1)
        self.assertEqual(page.events.count("login"), 1)

    async def test_unknown_idp_footer_is_not_a_factor(self):
        _, page, result = await self.run_flow("unknown")
        self.assertIs(result, False)
        self.assertNotIn("footer", page.events)
        self.assertNotIn("energy_navigation", page.events)

    async def test_real_mfa_selects_one_factor_and_requests_one_code(self):
        _, page, result = await self.run_flow("mfa")
        self.assertEqual(result, "MFA_REQUIRED")
        self.assertEqual(page.events.count("factor"), 1)
        self.assertEqual(page.events.count("send"), 1)
        self.assertEqual(page.events.count("login"), 1)
        self.assertNotIn("footer", page.events)

    async def test_unknown_challenge_hidden_and_untrusted_stop(self):
        for scenario in ("captcha", "hidden", "untrusted"):
            with self.subTest(scenario=scenario):
                _, page, result = await self.run_flow(scenario)
                self.assertIs(result, False)
                self.assertFalse(set(page.events) & {"factor", "send", "otp_fill", "footer", "energy_navigation"})
                self.assertEqual(page.events.count("login"), 1)

    async def test_navigation_during_visibility_or_factor_or_send_stops_actions(self):
        for boundary in ("visibility", "factor", "send"):
            with self.subTest(boundary=boundary):
                _, page, result = await self.run_flow("mfa", boundary, code="000000")
                self.assertIs(result, False)
                self.assertNotIn("otp_fill", page.events)
                self.assertLessEqual(page.events.count("send"), 1)
                if boundary != "send":
                    self.assertNotIn("send", page.events)
                if boundary == "visibility":
                    self.assertNotIn("factor", page.events)

    async def test_otp_continuation_rejects_account_or_untrusted_before_dom_access(self):
        for url in (ACCOUNT, "https://evil.invalid/", "http://id.myaccount.psegliny.com/"):
            client = browser.PSEGAutoLogin("fixture", "fixture")
            client.page = types.SimpleNamespace(url=url)
            with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
                self.assertIsNone(await client.continue_after_mfa("000000"))
            self.assertEqual(client.mfa_failure, "mfa_submission")

    async def test_supplied_code_uses_one_send_fill_verify_then_real_capture(self):
        _, page, result = await self.run_flow("mfa", code="000000")
        self.assertIs(result, True)
        for action in ("login", "factor", "send", "otp_fill", "verify", "capture_storage"):
            self.assertEqual(page.events.count(action), 1, action)

    async def test_existing_code_field_never_sends_again(self):
        _, page, result = await self.run_flow("already_sent")
        self.assertEqual(result, "MFA_REQUIRED")
        self.assertFalse(set(page.events) & {"factor", "send", "footer"})

    async def test_uncertain_send_stops_without_retry_or_secret_logging(self):
        with self.assertLogs(browser._LOGGER, level="INFO") as logs:
            client, page, result = await self.run_flow("uncertain_send")
        self.assertIs(result, False)
        self.assertEqual(page.events.count("send"), 1)
        with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
            # Even an accidental helper re-entry cannot repeat an uncertain send.
            page.factor_selected = False
            page.sent = False
            self.assertFalse(await client.prepare_manual_mfa())
        self.assertEqual(page.events.count("send"), 1)
        output = " ".join(logs.output)
        for secret in ("fixture private provider detail", "fixture@example.invalid", "fixture-password", "fixture-cookie", "fixture-token"):
            self.assertNotIn(secret, output)

    def test_identity_origin_is_exact(self):
        self.assertTrue(browser.PSEGAutoLogin.is_identity_origin(IDP))
        self.assertTrue(browser.PSEGAutoLogin.is_identity_origin("https://id.myaccount.psegliny.com:443/"))
        for url in (ACCOUNT, "https://evil.invalid/id.myaccount.psegliny.com",
                    "https://id.myaccount.psegliny.com.evil.invalid/",
                    "https://user@id.myaccount.psegliny.com/",
                    "https://id.myaccount.psegliny.com:8443/",
                    "http://id.myaccount.psegliny.com/",
                    "https://id.myaccount.psegliny.com:bad/"):
            self.assertFalse(browser.PSEGAutoLogin.is_identity_origin(url), url)
