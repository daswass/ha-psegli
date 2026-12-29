"""Offline regression coverage for issue #17; no browser/provider traffic."""
import asyncio
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'addons/psegli-automation'))
stub = types.ModuleType("playwright.async_api")
for name in ("async_playwright", "Browser", "Page", "BrowserContext"):
    setattr(stub, name, MagicMock())
sys.modules.setdefault("playwright", types.ModuleType("playwright"))
sys.modules["playwright.async_api"] = stub
spec = importlib.util.spec_from_file_location("readiness_browser", ROOT / "addons/psegli-automation/auto_login.py")
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)


class Readiness(unittest.IsolatedAsyncioTestCase):
    def make_browser(self, tmp):
        c = browser.PSEGAutoLogin("fake@example.invalid", "not-real")
        c.state_path = Path(tmp) / "sessions/state.json"
        token = types.SimpleNamespace(count=AsyncMock(return_value=1), input_value=AsyncMock(return_value="fake-token"))
        c.page = types.SimpleNamespace(url=c.final_dashboard, locator=lambda _: types.SimpleNamespace(first=token))
        chart = {"Data": {"series": [{"name": "Meter", "type": "column", "data": [{"x": 1794614400000, "y": 1}]}]}}
        response = types.SimpleNamespace(status=200, url=c.final_dashboard + "/ChartData", json=AsyncMock(return_value=chart))
        c.context = types.SimpleNamespace(request=types.SimpleNamespace(get=AsyncMock(return_value=response)), cookies=AsyncMock(return_value=[dict(name="MM_SID", value="fake")]), storage_state=AsyncMock(return_value={"cookies": [dict(name="MM_SID", value="fake")], "origins": []}))
        return c, token

    async def test_valid_dashboard_without_network_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            c, _ = self.make_browser(tmp)
            c.page.wait_for_load_state = AsyncMock(side_effect=AssertionError("must not wait for idle"))
            self.assertTrue(await c.wait_for_verified_dashboard(timeout=0.1))
            c.page.wait_for_load_state.assert_not_called()
            c.context.request.get.assert_awaited_once()
            self.assertTrue(c.state_path.exists())

    async def test_protected_denial_never_captures_even_with_dashboard_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            c, _ = self.make_browser(tmp)
            response = c.context.request.get.return_value
            response.status = 403
            self.assertFalse(await c.wait_for_verified_dashboard(timeout=0.01))
            c.context.storage_state.assert_not_awaited()
            response.json.assert_not_awaited()
            self.assertGreaterEqual(c.context.request.get.await_count, 1)
            self.assertFalse(c.state_path.exists())
            self.assertFalse(c.login_cookies)

    async def test_delayed_token_and_cookie(self):
        with tempfile.TemporaryDirectory() as tmp:
            c, token = self.make_browser(tmp)
            token.count.side_effect = [0, 1, 1]
            c.context.cookies.side_effect = [[], [dict(name="MM_SID", value="fake")]]
            with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
                self.assertTrue(await c.wait_for_verified_dashboard(timeout=0.1))
            self.assertEqual(token.count.await_count, 3)
            c.context.storage_state.assert_awaited_once()

    async def test_missing_evidence_and_wrong_locations_fail_closed(self):
        cases = ["missing_token", "empty_token", "missing_cookie", "empty_cookie", "wrong_host", "wrong_path", "login", "http"]
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                c, token = self.make_browser(tmp)
                if case == "missing_token": token.count.return_value = 0
                if case == "empty_token": token.input_value.return_value = " "
                if case == "missing_cookie": c.context.cookies.return_value = []
                if case == "empty_cookie": c.context.cookies.return_value = [dict(name="MM_SID", value="")]
                if case == "wrong_host": c.page.url = "https://evil.invalid/mysmartenergy.psegliny.com/Dashboard"
                if case == "wrong_path": c.page.url += "/other"
                if case == "login": c.page.url = "https://id.myaccount.psegliny.com/oauth2"
                if case == "http": c.page.url = c.page.url.replace("https:", "http:")
                self.assertFalse(await c.wait_for_verified_dashboard(timeout=0.01))
                c.context.storage_state.assert_not_called()
                self.assertFalse(c.state_path.exists())

    async def test_non_timeout_error_propagates(self):
        c = browser.PSEGAutoLogin("fake", "fake")
        c.finalize_session = AsyncMock(side_effect=OSError("private detail"))
        with self.assertRaises(OSError):
            await c.wait_for_verified_dashboard(timeout=0.1)

    async def test_mfa_actual_method_never_requires_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            c, _ = self.make_browser(tmp)
            inp = types.SimpleNamespace(get_attribute=AsyncMock(return_value="6"), click=AsyncMock(), fill=AsyncMock())
            btn = types.SimpleNamespace(is_visible=AsyncMock(return_value=True), click=AsyncMock())
            frame = types.SimpleNamespace(wait_for_selector=AsyncMock(return_value=inp), query_selector=AsyncMock(return_value=btn))
            c.page.main_frame = frame
            c.page.frames = [frame]
            c.page.url = c.id_domain
            c.page.query_selector = AsyncMock(return_value=None)
            async def redirected(*args, **kwargs):
                c.page.url = c.dashboard_url if c.page.url == c.id_domain else c.final_dashboard
            c.page.wait_for_url = AsyncMock(side_effect=redirected)
            async def load(state, **kwargs):
                self.assertNotEqual(state, "networkidle")
            c.page.wait_for_load_state = AsyncMock(side_effect=load)
            c.page.goto = AsyncMock()
            c.page.mouse = types.SimpleNamespace(wheel=AsyncMock())
            with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
                self.assertEqual(await c.continue_after_mfa("000000"), "MM_SID=fake")
            self.assertIsNone(c.mfa_failure)
            inp.fill.assert_awaited_once_with("000000")
            btn.click.assert_awaited_once()

    async def test_rejected_mfa_never_captures_session_or_resubmits(self):
        c = browser.PSEGAutoLogin("fake", "fake")
        inp = types.SimpleNamespace(get_attribute=AsyncMock(return_value="6"), click=AsyncMock(), fill=AsyncMock())
        btn = types.SimpleNamespace(is_visible=AsyncMock(return_value=True), click=AsyncMock())
        frame = types.SimpleNamespace(wait_for_selector=AsyncMock(return_value=inp), query_selector=AsyncMock(return_value=btn))
        c.page = types.SimpleNamespace(main_frame=frame, frames=[frame], query_selector=AsyncMock(return_value=None), wait_for_url=AsyncMock(side_effect=TimeoutError()), url="https://id.myaccount.psegliny.com/oauth2")
        c.capture_verified_session = AsyncMock()
        with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
            self.assertIsNone(await c.continue_after_mfa("000000"))
        self.assertEqual(c.mfa_failure, "mfa_not_completed")
        c.capture_verified_session.assert_not_called()
        inp.fill.assert_awaited_once_with("000000")
        btn.click.assert_awaited_once()

    async def test_ordinary_login_actual_method_uses_readiness_not_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            c, _ = self.make_browser(tmp)
            element = types.SimpleNamespace(click=AsyncMock(), fill=AsyncMock())
            c.page.set_default_timeout = MagicMock()
            c.page.goto = AsyncMock()
            c.page.wait_for_selector = AsyncMock(return_value=element)
            c.page.query_selector = AsyncMock(return_value=element)
            c.page.wait_for_url = AsyncMock()
            async def account_content():
                c.page.url = c.dashboard_url
                return "dashboard"
            c.page.content = AsyncMock(side_effect=account_content)
            async def energy_goto(url, **kwargs):
                if url == c.mysmartenergy_redirect:
                    c.page.url = c.final_dashboard
            c.page.goto.side_effect = energy_goto
            c.page.mouse = types.SimpleNamespace(wheel=AsyncMock())
            async def load(state, **kwargs):
                self.assertNotEqual(state, "networkidle")
            c.page.wait_for_load_state = AsyncMock(side_effect=load)
            with patch.object(browser.asyncio, "sleep", new=AsyncMock()):
                self.assertTrue(await c.simulate_realistic_browsing())
            self.assertTrue(c.state_path.exists())

    async def test_cleanup_attempts_both_independent_resources(self):
        c = browser.PSEGAutoLogin("fake", "fake")
        c.browser = types.SimpleNamespace(close=AsyncMock(side_effect=RuntimeError()))
        c.playwright = types.SimpleNamespace(stop=AsyncMock())
        await c.cleanup()
        c.playwright.stop.assert_awaited_once()


class Endpoint(unittest.IsolatedAsyncioTestCase):
    def api(self):
        with patch.dict(sys.modules, {"auto_login": browser, "uvicorn": types.ModuleType("uvicorn")}):
            spec = importlib.util.spec_from_file_location("readiness_api", ROOT / "addons/psegli-automation/run.py")
            api = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(api)
        return api

    async def test_actual_mfa_failure_stages_and_endpoint_cleanup(self):
        for scenario in ("rejected", "energy_navigation", "missing_token", "missing_cookie"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                api = self.api()
                c, token = Readiness().make_browser(tmp)
                inp = types.SimpleNamespace(get_attribute=AsyncMock(return_value="6"), click=AsyncMock(), fill=AsyncMock())
                btn = types.SimpleNamespace(is_visible=AsyncMock(return_value=True), click=AsyncMock())
                frame = types.SimpleNamespace(wait_for_selector=AsyncMock(return_value=inp), query_selector=AsyncMock(return_value=btn))
                c.page.main_frame = frame
                c.page.frames = [frame]
                c.page.url = c.id_domain
                c.page.query_selector = AsyncMock(return_value=None)
                c.page.wait_for_load_state = AsyncMock()
                c.page.goto = AsyncMock()
                c.page.mouse = types.SimpleNamespace(wheel=AsyncMock())
                waits = [TimeoutError()] if scenario == "rejected" else [None, TimeoutError()] if scenario == "energy_navigation" else [None, None]
                async def redirected(*args, **kwargs):
                    outcome = waits.pop(0)
                    if isinstance(outcome, BaseException):
                        raise outcome
                    c.page.url = c.dashboard_url if c.page.url in (c.id_domain, "https://id.myaccount.psegliny.com/oauth2") else c.final_dashboard
                c.page.wait_for_url = AsyncMock(side_effect=redirected)
                if scenario == "missing_token": token.count.return_value = 0
                if scenario == "missing_cookie": c.context.cookies.return_value = []
                if scenario == "rejected": c.page.url = "https://id.myaccount.psegliny.com/oauth2"
                original_wait = c.wait_for_verified_dashboard
                c.wait_for_verified_dashboard = lambda: original_wait(timeout=0.01)
                c.cleanup = AsyncMock()
                api._mfa_session = c
                # Real yielding is needed for wait_for's deadline in failures.
                real_sleep = asyncio.sleep
                async def fast_sleep(delay):
                    await real_sleep(0)
                with patch.object(browser.asyncio, "sleep", new=fast_sleep):
                    response = await api.login_mfa(api.MfaRequest(code="000000"))
                self.assertFalse(response.success)
                self.assertIsNone(response.cookies)
                self.assertEqual(c.mfa_failure, "mfa_not_completed" if scenario == "rejected" else "post_mfa_navigation" if scenario == "energy_navigation" else "post_mfa_readiness")
                self.assertEqual("Verification completed" in response.error, scenario != "rejected")
                self.assertFalse(c.state_path.exists())
                c.context.storage_state.assert_not_called()
                c.cleanup.assert_awaited_once()
                self.assertIsNone(api._mfa_session)
                self.assertFalse(api._auth_lock.locked())
                btn.click.assert_awaited_once()

    async def test_classification_and_cleanup(self):
        for failure in (None, "mfa_submission", "mfa_not_completed", "post_mfa_navigation", "post_mfa_readiness"):
            with self.subTest(failure=failure):
                api = self.api()
                fake = types.SimpleNamespace(continue_after_mfa=AsyncMock(return_value=None), cleanup=AsyncMock(), mfa_failure=failure)
                api._mfa_session = fake
                response = await api.login_mfa(api.MfaRequest(code="000000"))
                self.assertFalse(response.success)
                self.assertEqual("Verification completed" in response.error, failure in {"post_mfa_navigation", "post_mfa_readiness"})
                self.assertNotIn("invalid or expired", response.error)
                fake.cleanup.assert_awaited_once()
                self.assertIsNone(api._mfa_session)
                self.assertFalse(api._auth_lock.locked())

    async def test_success_exception_cancellation_cleanup(self):
        for outcome in ("fake-cookie", RuntimeError("secret"), asyncio.CancelledError()):
            with self.subTest(outcome=type(outcome).__name__):
                api = self.api()
                fake = types.SimpleNamespace(continue_after_mfa=AsyncMock(), cleanup=AsyncMock(), rearm_after_manual=AsyncMock(), format_cookies_for_api=lambda: "fake-cookie")
                if isinstance(outcome, BaseException): fake.continue_after_mfa.side_effect = outcome
                else: fake.continue_after_mfa.return_value = outcome
                api._mfa_session = fake
                if isinstance(outcome, asyncio.CancelledError):
                    with self.assertRaises(asyncio.CancelledError):
                        await api.login_mfa(api.MfaRequest(code="000000"))
                else:
                    response = await api.login_mfa(api.MfaRequest(code="000000"))
                    self.assertEqual(response.success, isinstance(outcome, str))
                    self.assertNotIn("secret", response.error or "")
                fake.cleanup.assert_awaited_once()
                self.assertIsNone(api._mfa_session)
                self.assertFalse(api._auth_lock.locked())
