"""Offline primary login, durable breaker and endpoint safety regressions."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / 'addons/psegli-automation'
sys.path.insert(0, str(ADDON))

def module(name):
    spec = importlib.util.spec_from_file_location(name, ADDON / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

recovery = module('recovery')
primary = module('primary_recovery')

class GateTests(unittest.TestCase):
    def test_durable_restart_and_account_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = recovery.RecoveryGate('PRIMARY', tmp)
            self.assertTrue(a.reserve())
            self.assertFalse(recovery.RecoveryGate(' primary ', tmp).reserve())
            self.assertTrue(recovery.RecoveryGate('different', tmp).reserve())
            self.assertNotIn('PRIMARY', a.path.read_text())
            self.assertEqual(a.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(a.root.stat().st_mode & 0o777, 0o700)

    def test_success_cooldown_then_one_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = recovery.RecoveryGate('fake', tmp, clock=lambda: 100)
            self.assertTrue(a.reserve()); a.verified()
            self.assertFalse(a.reserve())
            a.clock = lambda: 1900
            self.assertTrue(a.reserve()); self.assertFalse(a.reserve())

    def test_corrupt_unreadable_unknown_state_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = recovery.RecoveryGate('fake', tmp)
            for value in ['broken', '[]', '{"version":2}', '{"version":1,"state":"ready","not_before":NaN}']:
                a.path.write_text(value); a.path.chmod(0o600)
                self.assertFalse(a.reserve())
            a.path.write_text('{"version":1,"state":"ready","not_before":0}')
            a.path.chmod(0o644); self.assertFalse(a.reserve())
            a.path.chmod(0o600)
            with patch.object(a, 'write', side_effect=OSError('SECRET')):
                self.assertFalse(a.reserve())

    def test_symlink_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = recovery.RecoveryGate('fake', tmp)
            a.path.symlink_to(Path(tmp)/'missing')
            self.assertFalse(a.reserve())

class Page:
    def __init__(self, outcome='success', hidden=False):
        self.url = 'https://id.myaccount.psegliny.com/login'
        self.outcome = outcome; self.hidden = hidden; self.listeners = {}
        self.clicks = 0; self.fills = []; self.navigation = []
    def on(self, event, callback): self.listeners[event] = callback
    def remove_listener(self, event, callback): self.listeners.pop(event)
    async def goto(self, url, **kwargs): self.navigation.append(url)
    async def route(self, pattern, handler): pass
    async def unroute(self, pattern, handler): pass
    async def unroute_all(self, **kwargs): pass
    async def evaluate(self, expression):
        category = 'otp' if self.outcome == 'initial_challenge' or (self.clicks and self.outcome in {'mfa', 'captcha', 'invalid'}) else 'none'
        return {'matched_category': category, 'form_ready': True}
    async def evaluate_handle(self, expression): return types.SimpleNamespace(dispose=AsyncMock())
    def bind(self, element):
        element.element_handle = AsyncMock(return_value=element)
        element.evaluate = AsyncMock(return_value=True)
        element.dispose = AsyncMock()
        return element
    def locator(self, selector):
        if 'one-time-code' in selector:
            initial = self.outcome == 'initial_challenge'
            challenged = self.clicks and self.outcome in {'mfa', 'captcha', 'invalid'}
            return types.SimpleNamespace(all=AsyncMock(return_value=[types.SimpleNamespace(is_visible=AsyncMock(return_value=bool(initial or challenged))) ]))
        async def fill(value): self.fills.append(value)
        return types.SimpleNamespace(count=AsyncMock(return_value=1), first=self.bind(types.SimpleNamespace(count=AsyncMock(return_value=1), fill=fill)))
    def get_by_role(self, role, **kwargs):
        async def click(**kwargs):
            self.clicks += 1
            if self.outcome in {'success','telemetry','unfinished'}:
                request=types.SimpleNamespace(method='POST',url=self.url+'/credential',post_data='{"credentials":{"password":"SECRET"}}')
                telemetry=types.SimpleNamespace(method='POST',url=self.url+'/telemetry',post_data='{"event":"login"}')
                if self.outcome != 'telemetry':self.listeners['request'](request)
                observed=request if self.outcome == 'success' else telemetry
                self.listeners['request'](telemetry)
                response=types.SimpleNamespace(url=observed.url,request=observed,finished=AsyncMock())
                if self.outcome == 'success': self.listeners['requestfinished'](request)
                self.url = 'https://myaccount.psegliny.com/dashboards'
        return self.bind(types.SimpleNamespace(count=AsyncMock(return_value=1), click=click))

class PrimaryTests(unittest.IsolatedAsyncioTestCase):
    def browser(self, outcome='success'):
        return types.SimpleNamespace(page=Page(outcome), email='fake',password='SECRET',
            login_page_url='https://myaccount.psegliny.com/user/login',
            mysmartenergy_redirect='https://myaccount.psegliny.com/LI/Header/RedirectMDMWidget',
            is_account_dashboard=lambda url: url == 'https://myaccount.psegliny.com/dashboards',
            wait_for_verified_dashboard=AsyncMock(return_value=True))
    async def test_normal_primary_one_submit_and_verified_data(self):
        b = self.browser()
        self.assertTrue(await primary.primary_attempt(b))
        self.assertEqual(b.page.clicks, 1); b.wait_for_verified_dashboard.assert_awaited_once()
        self.assertFalse(b.page.listeners)
    async def test_initial_or_post_submit_challenge_never_factor_click(self):
        for outcome in ['initial_challenge', 'mfa', 'captcha', 'invalid']:
            b = self.browser(outcome)
            self.assertFalse(await primary.primary_attempt(b))
            self.assertEqual(b.page.clicks, 0 if outcome == 'initial_challenge' else 1)
            b.wait_for_verified_dashboard.assert_not_called()
    async def test_unknown_origin_never_filled(self):
        b = self.browser(); b.page.url = 'https://id.myaccount.psegliny.com.evil.invalid/login'
        self.assertFalse(await primary.primary_attempt(b)); self.assertFalse(b.page.fills)
    async def test_hidden_template_not_a_challenge(self):
        b = self.browser(); self.assertIsNone((await primary.human_action(b.page)).stop_stage)
    async def test_incomplete_submission_never_retried(self):
        b = self.browser('incomplete')
        self.assertFalse(await primary.primary_attempt(b, timeout=0.25)); self.assertEqual(b.page.clicks, 1)
    async def test_unrelated_post_and_unfinished_credentials_never_complete(self):
        for outcome in ['telemetry','unfinished']:
            b=self.browser(outcome)
            self.assertFalse(await primary.primary_attempt(b,timeout=0.25))
            self.assertEqual(b.page.clicks,1)
            b.wait_for_verified_dashboard.assert_not_called()
    async def test_protected_failure_not_success(self):
        b = self.browser(); b.wait_for_verified_dashboard.return_value=False
        self.assertFalse(await primary.primary_attempt(b)); self.assertEqual(b.page.clicks,1)

class EndpointTests(unittest.IsolatedAsyncioTestCase):
    def api(self):
        stub=types.ModuleType('auto_login'); stub.PSEGAutoLogin=MagicMock(); stub.get_fresh_cookies=AsyncMock()
        with patch.dict(sys.modules, {'auto_login':stub, 'uvicorn':types.ModuleType('uvicorn')}):
            return module('run')
    async def test_pending_or_busy_never_reserves(self):
        api=self.api(); req=api.RecoveryRequest(username='fake',password='SECRET')
        await api._auth_lock.acquire()
        self.assertFalse((await api.recover_session(req)).success); api._auth_lock.release()
        api._mfa_session=object()
        self.assertFalse((await api.recover_session(req)).success); api.PSEGAutoLogin.assert_not_called()
    async def test_failure_restart_cancellation_and_success(self):
        for outcome in [False, True, asyncio.CancelledError(), RuntimeError('SECRET')]:
            with tempfile.TemporaryDirectory() as tmp:
                api=self.api(); req=api.RecoveryRequest(username='fake',password='SECRET')
                gate=recovery.RecoveryGate('fake',tmp)
                stub=types.ModuleType('recovery'); stub.RecoveryGate=lambda username:gate
                attempt=types.ModuleType('primary_recovery'); attempt.primary_attempt=AsyncMock()
                if isinstance(outcome,BaseException): attempt.primary_attempt.side_effect=outcome
                else: attempt.primary_attempt.return_value=outcome
                fake=types.SimpleNamespace(setup_browser=AsyncMock(return_value=True),format_cookies_for_api=MagicMock(return_value='MM_SID=fake'),cleanup=AsyncMock())
                api.PSEGAutoLogin.return_value=fake
                with patch.dict(sys.modules,{'recovery':stub,'primary_recovery':attempt}):
                    if isinstance(outcome,asyncio.CancelledError):
                        with self.assertRaises(asyncio.CancelledError):await api.recover_session(req)
                    else:
                        result=await api.recover_session(req);self.assertEqual(result.success,outcome is True)
                        self.assertNotIn('SECRET', str(result))
                    self.assertFalse((await api.recover_session(req)).success)
                api.PSEGAutoLogin.assert_called_once();fake.cleanup.assert_awaited_once()
                self.assertTrue(fake.unattended);self.assertFalse(api._auth_lock.locked())
