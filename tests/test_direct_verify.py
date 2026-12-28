"""Direct verification fixtures: no provider traffic, credentials, or real browser."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

P=Path(__file__).resolve().parents[1]/'addons/psegli-automation/direct_verify.py'
spec=importlib.util.spec_from_file_location('direct_test',P)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Element:
    async def fill(self,*a):pass
    async def check(self):pass
    async def click(self,**kwargs):await self.page.clicked()
    async def all(self):return []

class Page:
    def __init__(self,mode='success'):
        self.mode=mode;self.url=m.ORIGIN+'/';self.handlers={};self.clicks=0
    def on(self,k,v):self.handlers[k]=v
    def remove_listener(self,k,v):self.handlers.pop(k)
    async def goto(self,*a,**k):pass
    def locator(self,*a):return Element()
    def get_by_role(self,*a,**k):
        e=Element();e.page=self;return e
    async def clicked(self):
        self.clicks+=1
        if self.mode=='unsubmitted':return
        req=SimpleNamespace(method='POST',url=m.ORIGIN+'/Home/Login')
        self.handlers['request'](req)
        self.handlers['response'](SimpleNamespace(request=req,url=req.url))
        if self.mode=='success':self.url=m.ORIGIN+'/Dashboard'
        if self.mode=='delayed':asyncio.get_running_loop().call_later(.02,setattr,self,'url',m.ORIGIN+'/Dashboard')

class DirectTests(unittest.IsolatedAsyncioTestCase):
    def client(self,mode='success'):
        p=Page(mode);v=m.DirectVerifier()
        async def evidence(page):
            active=bool(page.clicks)
            return dict(challenge_visible=active and mode=='captcha',mfa_visible=active and mode=='mfa',login_error_visible=active and mode=='invalid',password_setup_visible=False)
        v.evidence=evidence;v.protected=AsyncMock(return_value=True)
        return v,p
    async def test_normal_success_observes_actual_post_and_protected(self):
        v,p=self.client();r=await v.attempt(p,None,'fake','SECRET')
        self.assertTrue(r['success']);self.assertTrue(r['diagnostics']['login_post_observed']);v.protected.assert_awaited_once();self.assertEqual(p.clicks,1);self.assertEqual(p.handlers,{})
        self.assertNotIn('SECRET',str(r))
    async def test_delayed_navigation_waited(self):
        v,p=self.client('delayed');self.assertTrue((await v.attempt(p,None,'fake','fake',timeout=1))['success'])
    async def test_unsubmitted_not_bad_password(self):
        v,p=self.client('unsubmitted');r=await v.attempt(p,None,'fake','fake',timeout=.01)
        self.assertEqual(r['status'],'submission_incomplete');v.protected.assert_not_awaited();self.assertEqual(p.clicks,1)
    async def test_mfa_and_captcha_no_interaction_or_codes(self):
        for mode in ['mfa','captcha']:
            v,p=self.client(mode);r=await v.attempt(p,None,'fake','fake')
            self.assertEqual(r['status'],'human_action_required');self.assertEqual(r['diagnostics']['mfa_requests'],0);self.assertEqual(p.clicks,1);v.protected.assert_not_awaited()
    async def test_explicit_invalid_no_retry(self):
        v,p=self.client('invalid');self.assertEqual((await v.attempt(p,None,'fake','fake'))['status'],'credentials_rejected');self.assertEqual(p.clicks,1)
    async def test_shell_not_success(self):
        v,p=self.client();v.protected.return_value=False
        self.assertEqual((await v.attempt(p,None,'fake','fake'))['status'],'protected_data_unavailable')
    async def test_saved_session_no_credential_click(self):
        v,p=self.client();p.url=m.ORIGIN+'/Dashboard';r=await v.attempt(p,None,'fake','fake');self.assertTrue(r['success']);self.assertEqual(p.clicks,0)
    async def test_cancel_detaches_listeners(self):
        v,p=self.client('unsubmitted');t=asyncio.create_task(v.attempt(p,None,'fake','fake'));await asyncio.sleep(.01);t.cancel()
        with self.assertRaises(asyncio.CancelledError):await t
        self.assertEqual(p.handlers,{})
    async def test_visible_not_count(self):
        v=m.DirectVerifier();p=SimpleNamespace(locator=lambda _:SimpleNamespace(all=AsyncMock(return_value=[SimpleNamespace(is_visible=AsyncMock(return_value=False))])))
        self.assertFalse(await v.visible(p,'fixture'))
    def test_mode_scoped_profile_and_no_plain_username(self):
        v=m.DirectVerifier();self.assertNotEqual(v.profile_path('a'),v.profile_path('b'));self.assertEqual(v.profile_path(' A '),v.profile_path('a'));self.assertEqual(v.profile_path('a').parent,Path('/data/direct-verification'))
    def test_exact_trusted_routes(self):
        self.assertTrue(m.trusted(m.ORIGIN+'/Dashboard','/Dashboard'))
        for u in ['http://mysmartenergy.psegliny.com/Dashboard',m.ORIGIN+'.evil/Dashboard',m.ORIGIN+':444/Dashboard',m.ORIGIN+'/Dashboard-fake']:
            self.assertFalse(m.trusted(u,'/Dashboard'))
    def test_chart_structure_actual_numeric_observations(self):
        self.assertTrue(m.chart_valid({'Data':{'series':[{'name':'Meter - Off-Peak','type':'column','data':[{'x':1794614400000,'y':0}]}]}}))
        for data in [{},{'Data':{'series':[]}},{'Data':{'series':[{'data':[[1,None]]}]}},{'Data':{'series':[{'data':[[1,True]]}]}},{'Data':{'series':[{'data':[[1,float('nan')]]}]}},{'AjaxResults':[{'Action':'Redirect'}]}]:self.assertFalse(m.chart_valid(data))

class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_protected_http_json_and_timeout_fail_closed(self):
        v=m.DirectVerifier()
        for status,url,error in [(200,m.ORIGIN+'/Dashboard/ChartData',ValueError('SECRET')),(500,m.ORIGIN+'/Dashboard/ChartData',None),(200,'https://evil.invalid/Dashboard/ChartData',None)]:
            r=SimpleNamespace(status=status,url=url,json=AsyncMock(side_effect=error,return_value={}))
            self.assertFalse(await v.protected(SimpleNamespace(request=SimpleNamespace(get=AsyncMock(return_value=r)))))
        self.assertFalse(await v.protected(SimpleNamespace(request=SimpleNamespace(get=AsyncMock(side_effect=TimeoutError('SECRET'))))))
    async def test_initial_error_preserved_without_click(self):
        v=m.DirectVerifier();p=Page();v.evidence=AsyncMock(return_value=dict(challenge_visible=False,mfa_visible=False,login_error_visible=True,password_setup_visible=False))
        r=await v.attempt(p,None,'fake','fake');self.assertEqual(r['status'],'credentials_rejected');self.assertTrue(r['diagnostics']['login_error_visible']);self.assertEqual(p.clicks,0)
    def test_comparison_and_invalid_timestamp_not_usage(self):
        for name,x in [('Temperature',1794614400000),('Meter - Off-Peak','bad'),('Meter - Off-Peak',1)]:
            self.assertFalse(m.chart_valid({'Data':{'series':[{'name':name,'type':'column','data':[{'x':x,'y':1}]}]}}))
    async def test_run_cleanup_failure_still_stops_and_cancel_cleans(self):
        import tempfile,sys,types
        from unittest.mock import MagicMock,patch
        with tempfile.TemporaryDirectory() as tmp:
            c=SimpleNamespace(pages=[object()],close=AsyncMock(side_effect=TimeoutError()))
            pw=SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=AsyncMock(return_value=c)),stop=AsyncMock())
            manager=SimpleNamespace(start=AsyncMock(return_value=pw));module=types.ModuleType('playwright.async_api');module.async_playwright=MagicMock(return_value=manager)
            v=m.DirectVerifier(Path(tmp)/'direct');v.attempt=AsyncMock(return_value={'success':True})
            with patch.dict(sys.modules,{'playwright.async_api':module}):
                self.assertTrue((await v.run('fake','fake'))['success']);pw.stop.assert_awaited_once()
                v.attempt.side_effect=asyncio.CancelledError()
                with self.assertRaises(asyncio.CancelledError):await v.run('fake','fake')
            self.assertEqual(c.close.await_count,2);self.assertEqual(pw.stop.await_count,2)
    async def test_symlink_root_rejected(self):
        import tempfile,sys,types
        from unittest.mock import MagicMock,patch
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'link';root.symlink_to(tmp)
            module=types.ModuleType('playwright.async_api');module.async_playwright=MagicMock()
            with patch.dict(sys.modules,{'playwright.async_api':module}):r=await m.DirectVerifier(root).run('fake','fake')
            self.assertEqual(r['status'],'unsafe_profile_directory');module.async_playwright.assert_not_called()

class FinalReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_challenge_selector_excludes_badge_anchor(self):
        from bs4 import BeautifulSoup
        class Node:
            async def is_visible(self): return True
        class Locator:
            def __init__(self,nodes):self.nodes=nodes
            async def all(self):return [Node() for _ in self.nodes]
        class DOM:
            def __init__(self,html):self.soup=BeautifulSoup(html,'html.parser')
            def locator(self,selector):return Locator(self.soup.select(selector))
        for html,expected in [('<iframe title="reCAPTCHA" src="https://www.google.com/recaptcha/api2/anchor"></iframe>',False),('<iframe title="recaptcha challenge expires in two minutes" src="https://www.google.com/recaptcha/api2/bframe"></iframe>',True),('<iframe title="reCAPTCHA" src="https://www.google.com/recaptcha/enterprise/bframe"></iframe>',True)]:
            self.assertEqual((await m.DirectVerifier().evidence(DOM(html)))['challenge_visible'],expected)
    async def test_cancel_during_close_propagates_after_stop(self):
        import tempfile,sys,types
        from unittest.mock import MagicMock,patch
        entered=asyncio.Event()
        async def close():entered.set();await asyncio.Future()
        with tempfile.TemporaryDirectory() as tmp:
            c=SimpleNamespace(pages=[object()],close=close)
            pw=SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=AsyncMock(return_value=c)),stop=AsyncMock())
            module=types.ModuleType('playwright.async_api');module.async_playwright=MagicMock(return_value=SimpleNamespace(start=AsyncMock(return_value=pw)))
            v=m.DirectVerifier(Path(tmp)/'direct');v.attempt=AsyncMock(return_value={'success':True})
            with patch.dict(sys.modules,{'playwright.async_api':module}):
                task=asyncio.create_task(v.run('fake','fake'));await entered.wait();task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
            self.assertTrue(task.cancelled());pw.stop.assert_awaited_once()
