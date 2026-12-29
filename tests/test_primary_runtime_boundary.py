"""Actual browser class + primary flow; only Playwright wire boundary is fake.
No provider traffic, live credentials, or application state outside temp dirs.
"""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from test_primary_recovery import Page, primary

ADDON=Path(__file__).resolve().parents[1]/'addons/psegli-automation'
sys.path.insert(0, str(ADDON))
def real_browser_module():
    stub=types.ModuleType('playwright.async_api')
    for name in ('async_playwright','Browser','Page','BrowserContext'):setattr(stub,name,MagicMock())
    with patch.dict(sys.modules,{'playwright.async_api':stub}):
        spec=importlib.util.spec_from_file_location('runtime_boundary_browser',ADDON/'auto_login.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

class BootstrapPage(Page):
    def __init__(self,mode='delayed'):
        super().__init__();self.mode=mode;self.url='about:blank'
    async def goto(self,url,**kwargs):
        self.navigation.append(url);self.url=url
        if url.endswith('/user/login'):
            if self.mode=='immediate':self.url='https://id.myaccount.psegliny.com/login'
            elif self.mode=='delayed':asyncio.get_running_loop().call_later(.02,setattr,self,'url','https://id.myaccount.psegliny.com/login')
            elif self.mode=='unknown':self.url='https://untrusted.invalid/'
        elif url.endswith('/RedirectMDMWidget'):self.url='https://mysmartenergy.psegliny.com/Dashboard'
    def locator(self,selector):
        if '__RequestVerificationToken' in selector:
            return types.SimpleNamespace(first=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fixture-token')))
        return super().locator(selector)

class RuntimeBoundary(unittest.IsolatedAsyncioTestCase):
    async def make(self,tmp,mode='delayed'):
        real=real_browser_module();browser=real.PSEGAutoLogin('fixture@example.invalid','SECRET');browser.unattended=True;browser.state_path=Path(tmp)/'sessions'/'state.json'
        page=BootstrapPage(mode)
        chart={'Data':{'series':[{'name':'Meter - Off-Peak','type':'column','data':[{'x':1794614400000,'y':1}]}]}}
        response=types.SimpleNamespace(status=200,url='https://mysmartenergy.psegliny.com/Dashboard/ChartData',json=AsyncMock(return_value=chart))
        context=types.SimpleNamespace(new_page=AsyncMock(return_value=page),cookies=AsyncMock(return_value=[{'name':'MM_SID','value':'fixture-cookie'}]),request=types.SimpleNamespace(get=AsyncMock(return_value=response)),storage_state=AsyncMock(return_value={'cookies':[{'name':'MM_SID','value':'fixture-cookie'}],'origins':[]}))
        wire=types.SimpleNamespace(new_context=AsyncMock(return_value=context),close=AsyncMock())
        pw=types.SimpleNamespace(chromium=types.SimpleNamespace(launch=AsyncMock(return_value=wire)),stop=AsyncMock())
        with patch.object(real,'async_playwright',return_value=types.SimpleNamespace(start=AsyncMock(return_value=pw))):
            self.assertTrue(await browser.setup_browser())
        self.real_module=real;self.playwright_wire=pw
        return browser,page,context,wire
    async def test_delayed_bootstrap_reaches_real_capture_and_private_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser,page,context,wire=await self.make(tmp)
            with patch.dict(sys.modules,{'direct_verify':__import__('test_direct_verify').m}):
                self.assertTrue(await primary.primary_attempt(browser,timeout=1))
            self.assertEqual(page.clicks,1);context.request.get.assert_awaited_once()
            self.assertTrue(browser.state_path.exists());self.assertEqual(browser.state_path.stat().st_mode&0o777,0o600)
            self.assertEqual(wire.new_context.call_args.kwargs['storage_state'],None)
            self.assertFalse(page.listeners)
    async def test_known_bootstrap_timeout_no_credentials_or_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser,page,context,_=await self.make(tmp,'stuck')
            self.assertFalse(await primary.primary_attempt(browser,timeout=.05))
            self.assertEqual(page.clicks,0);self.assertFalse(page.fills);self.assertFalse(browser.state_path.exists());context.request.get.assert_not_called()
    async def test_unknown_origin_still_stops_without_waiting_or_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser,page,context,_=await self.make(tmp,'unknown')
            self.assertFalse(await primary.primary_attempt(browser,timeout=1));self.assertEqual(page.clicks,0);self.assertFalse(page.fills)

    async def test_endpoint_real_setup_flow_capture_gate_and_diagnostics(self):
        from test_primary_recovery import recovery
        with tempfile.TemporaryDirectory() as tmp:
            _,page,context,_=await self.make(tmp)
            real=self.real_module;pw=self.playwright_wire
            class Account(real.PSEGAutoLogin):
                def __init__(self,*args,**kwargs):
                    super().__init__(*args,**kwargs);self.state_path=Path(tmp)/'sessions'/'state.json'
            app_module=types.ModuleType('auto_login');app_module.PSEGAutoLogin=Account;app_module.get_fresh_cookies=AsyncMock()
            gate_module=types.ModuleType('recovery');gate_module.RecoveryGate=lambda username:recovery.RecoveryGate(username,Path(tmp)/'recovery')
            with patch.dict(sys.modules,{'auto_login':app_module,'uvicorn':types.ModuleType('uvicorn'),'primary_recovery':primary,'recovery':gate_module,'direct_verify':__import__('test_direct_verify').m}):
                spec=importlib.util.spec_from_file_location('runtime_boundary_api',ADDON/'run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
                with patch.object(real,'async_playwright',return_value=types.SimpleNamespace(start=AsyncMock(return_value=pw))):
                    result=await api.recover_session(api.RecoveryRequest(username='fixture@example.invalid',password='SECRET'))
                self.assertTrue(result.success)
                self.assertEqual({key: result.diagnostics[key] for key in ('stage', 'credential_clicks', 'credential_post_observed', 'credential_response_completed')}, {'stage':'verified','credential_clicks':1,'credential_post_observed':True,'credential_response_completed':True})
                self.assertEqual(result.diagnostics['reason'], 'verified')
                self.assertNotIn('SECRET',str(result));self.assertEqual(page.clicks,1);self.assertFalse(api._auth_lock.locked())
                self.assertFalse((await api.recover_session(api.RecoveryRequest(username='fixture@example.invalid',password='SECRET'))).success)
                self.assertEqual(page.clicks,1)
            self.assertEqual(recovery.RecoveryGate('fixture@example.invalid',Path(tmp)/'recovery').read()['state'],'ready')
            self.assertTrue((Path(tmp)/'sessions'/'state.json').exists());context.request.get.assert_awaited_once()
    async def test_bootstrap_challenge_stops_before_any_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            browser,page,context,_=await self.make(tmp,'stuck');page.outcome='initial_challenge'
            self.assertFalse(await primary.primary_attempt(browser,timeout=1));self.assertEqual(page.clicks,0);self.assertFalse(page.fills)
            self.assertEqual(browser.recovery_diagnostics['stage'],'human_action_required')
    def test_bootstrap_wait_is_exact_https_host_path_only(self):
        self.assertTrue(primary.account_bootstrap_page('https://myaccount.psegliny.com/user/login'))
        for url in ['http://myaccount.psegliny.com/user/login','https://myaccount.psegliny.com.evil/user/login','https://myaccount.psegliny.com/other','https://user@myaccount.psegliny.com/user/login','https://myaccount.psegliny.com:444/user/login']:
            self.assertFalse(primary.account_bootstrap_page(url))
