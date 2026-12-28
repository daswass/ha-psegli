"""Offline saved-only SSO bootstrap regressions; never contacts provider."""
import importlib.util
from pathlib import Path
import types
import unittest
from unittest.mock import AsyncMock, MagicMock

# Reuse the inert Playwright stub and browser loader from retention tests.
spec=importlib.util.spec_from_file_location("retention_sso",Path(__file__).with_name("test_session_retention.py"))
retention=importlib.util.module_from_spec(spec);spec.loader.exec_module(retention)
browser=retention.browser

class SavedSSO(unittest.IsolatedAsyncioTestCase):
    def client(self):
        c=browser.PSEGAutoLogin("fake@example.invalid","")
        c.load_storage_state=MagicMock(return_value={"cookies":[],"origins":[]})
        c.page=types.SimpleNamespace(url=c.dashboard_url,goto=AsyncMock(),wait_for_url=AsyncMock(),fill=AsyncMock(),click=AsyncMock())
        c.wait_for_verified_dashboard=AsyncMock(side_effect=[False,True])
        return c

    async def test_saved_identity_bootstrap_then_widget(self):
        c=self.client()
        self.assertTrue(await c.try_saved_session())
        self.assertEqual([x.args[0] for x in c.page.goto.await_args_list],[c.final_dashboard,c.login_page_url,c.mysmartenergy_redirect])
        c.page.fill.assert_not_called();c.page.click.assert_not_called()

    async def test_challenge_stops_without_widget_or_overwrite(self):
        c=self.client();c.page.url="https://id.myaccount.psegliny.com/oauth2/SECRET?token=SECRET"
        c.page.wait_for_url.side_effect=TimeoutError("SECRET")
        self.assertFalse(await c.try_saved_session())
        self.assertEqual(c.page.goto.await_count,2)
        self.assertEqual(c.wait_for_verified_dashboard.await_count,1)
        self.assertEqual(c.resume_diagnostics["result"],"account_authentication_required")
        self.assertNotIn("SECRET",str(c.resume_diagnostics))
        c.page.fill.assert_not_called();c.page.click.assert_not_called()

    async def test_direct_readiness_avoids_bootstrap(self):
        c=self.client();c.wait_for_verified_dashboard.side_effect=[True]
        self.assertTrue(await c.try_saved_session())
        self.assertEqual(c.page.goto.await_count,1);c.page.wait_for_url.assert_not_called()

    def test_account_route_exact_origin(self):
        self.assertTrue(browser.PSEGAutoLogin.is_account_dashboard("https://myaccount.psegliny.com/dashboards/"))
        for u in ["http://myaccount.psegliny.com/dashboards","https://myaccount.psegliny.com.evil.invalid/dashboards","https://myaccount.psegliny.com/dashboards-fake","https://user@myaccount.psegliny.com/dashboards","https://myaccount.psegliny.com:444/dashboards"]:
            self.assertFalse(browser.PSEGAutoLogin.is_account_dashboard(u))

class PageEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_only_fixed_boolean_evidence_and_no_values(self):
        c=browser.PSEGAutoLogin('fake','')
        loc=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(side_effect=AssertionError('must not read SECRET')))
        c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/oauth2/SECRET?token=SECRET',locator=MagicMock(return_value=loc))
        d=await c.safe_auth_page_evidence()
        self.assertEqual(d,{'location':'identity_provider','password_form_present':True,'otp_form_present':True,'alert_present':True})
        self.assertNotIn('SECRET',str(d));loc.input_value.assert_not_called()

    async def test_inspection_failure_suppresses_exception_details(self):
        c=browser.PSEGAutoLogin('fake','');c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/SECRET',locator=MagicMock(side_effect=RuntimeError('SECRET')))
        self.assertEqual(await c.safe_auth_page_evidence(),{'location':'identity_provider','inspection_unavailable':True})

class HttpEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_bad_status_getter_cannot_prevent_direct_success(self):
        class BrokenResponse:
            @property
            def status(self):raise RuntimeError('SECRET')
        c=SavedSSO().client();c.page.goto.return_value=BrokenResponse();c.wait_for_verified_dashboard.side_effect=[True]
        self.assertTrue(await c.try_saved_session());self.assertEqual(c.wait_for_verified_dashboard.await_count,1)
        self.assertNotIn('SECRET',str(c.resume_diagnostics))

    async def test_bad_status_getter_cannot_prevent_bootstrap_success(self):
        class BrokenResponse:
            @property
            def status(self):raise RuntimeError('SECRET')
        c=SavedSSO().client();c.page.goto.return_value=BrokenResponse()
        self.assertTrue(await c.try_saved_session());self.assertEqual(c.wait_for_verified_dashboard.await_count,2)
        self.assertNotIn('SECRET',str(c.resume_diagnostics))

    def test_status_allowlist(self):
        c=browser.PSEGAutoLogin('fake','')
        for status in ['SECRET',True,999,None]:c.observe_http_status(types.SimpleNamespace(status=status),'http')
        self.assertNotIn('http',c.resume_diagnostics)
        c.observe_http_status(types.SimpleNamespace(status=403),'http');self.assertEqual(c.resume_diagnostics['http'],403)
