import asyncio, importlib.util, sys, types, tempfile, unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import requests
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'addons/psegli-automation'))
pkg=types.ModuleType('retention_client');pkg.__path__=[str(ROOT/'custom_components/psegli')];sys.modules[pkg.__name__]=pkg
err=types.ModuleType('retention_client.exceptions');err.InvalidAuth=type('InvalidAuth',(Exception,),{});sys.modules[err.__name__]=err
from retention_client.psegli import PSEGLIClient
class Cookies(unittest.TestCase):
    def test_rotation_and_deletion_scope(self):
        from urllib3._collections import HTTPHeaderDict
        for domain in ['', 'mysmartenergy.psegliny.com','.mysmartenergy.psegliny.com','.psegliny.com']:
            for delete in [False,True]:
                with self.subTest(domain=domain,delete=delete):
                    c=PSEGLIClient('MM_SID=old')
                    h='MM_SID=new; Path=/; Secure'+('; Domain='+domain if domain else '')+('; Max-Age=0' if delete else '')
                    resp=requests.Response();resp.url='https://mysmartenergy.psegliny.com/Dashboard';resp.raw=types.SimpleNamespace(headers=HTTPHeaderDict({'Set-Cookie':h}))
                    c._reconcile_bootstrap(resp)
                    from email.message import Message
                    from http.cookiejar import CookieJar
                    from requests.cookies import MockRequest
                    message=Message();message.add_header('Set-Cookie',h)
                    raw_response=types.SimpleNamespace(info=lambda:message)
                    req=requests.Request('GET',resp.url).prepare()
                    c.session.cookies.extract_cookies(raw_response,MockRequest(req))
                    header=c.session.prepare_request(requests.Request('GET',resp.url)).headers.get('Cookie','')
                    self.assertNotIn('old',header);self.assertEqual(header.count('MM_SID='),0 if delete else 1)
    def test_structured_roundtrip_expiry_scope(self):
        c=PSEGLIClient('MM_SID=old');c.session.cookies.set('expired','no',domain='.psegliny.com',expires=1)
        restored=PSEGLIClient('');restored.restore_session(c.export_session())
        header=restored.session.prepare_request(requests.Request('GET','https://mysmartenergy.psegliny.com/Dashboard')).headers.get('Cookie','')
        self.assertIn('MM_SID=old',header);self.assertNotIn('expired',header)
# Browser module is imported with an inert Playwright stub; never launches a browser.
mod=types.ModuleType('playwright.async_api')
for name in ['async_playwright','Browser','Page','BrowserContext']:setattr(mod,name,MagicMock())
sys.modules.setdefault('playwright',types.ModuleType('playwright'));sys.modules['playwright.async_api']=mod
spec=importlib.util.spec_from_file_location('browser_retention',ROOT/'addons/psegli-automation/auto_login.py');browser=importlib.util.module_from_spec(spec);spec.loader.exec_module(browser)
class Browser(unittest.IsolatedAsyncioTestCase):
    async def test_verified_save_private_and_target_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=browser.PSEGAutoLogin('fake@example.invalid','not-real');c.state_path=Path(tmp)/'sessions/account.json'
            c.page=types.SimpleNamespace(url=c.final_dashboard,locator=lambda _:types.SimpleNamespace(first=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fake-token'))))
            c.context=types.SimpleNamespace(cookies=AsyncMock(return_value=[dict(name='MM_SID',value='fake')]),storage_state=AsyncMock(return_value={'cookies':[dict(name='MM_SID',value='fake')],'origins':[]}))
            self.assertTrue(await c.capture_verified_session());c.context.cookies.assert_awaited_once_with([c.final_dashboard])
            self.assertEqual(c.state_path.stat().st_mode&0o777,0o600);self.assertEqual(c.state_path.parent.stat().st_mode&0o777,0o700)
            self.assertEqual(c.load_storage_state(),{'cookies':[dict(name='MM_SID',value='fake')],'origins':[]})
    async def test_logged_out_not_persisted(self):
        c=browser.PSEGAutoLogin('fake','fake');c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/login')
        c.context=MagicMock();self.assertFalse(await c.capture_verified_session());c.context.storage_state.assert_not_called()
    async def test_saved_session_before_credentials(self):
        c=browser.PSEGAutoLogin('fake','fake');c.setup_browser=AsyncMock(return_value=True);c.try_saved_session=AsyncMock(return_value=True);c.rearm_after_manual=AsyncMock();c.simulate_realistic_browsing=AsyncMock();c.cleanup=AsyncMock();c.login_cookies={'MM_SID':'fake'}
        self.assertIn('MM_SID=',await c.get_cookies());c.simulate_realistic_browsing.assert_not_called()
if __name__=='__main__':unittest.main()
class PendingMFA(unittest.IsolatedAsyncioTestCase):
    async def test_login_idempotent_and_explicit_restart(self):
        sys.modules['auto_login']=browser
        sys.modules.setdefault('uvicorn',types.ModuleType('uvicorn'))
        spec=importlib.util.spec_from_file_location('addon_api',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        pending=types.SimpleNamespace(email='fake',cleanup=AsyncMock())
        api._mfa_session=pending
        result=await api.login(api.LoginRequest(username='fake',password='fake'))
        self.assertTrue(result.mfa_required);pending.cleanup.assert_not_called()
        created=types.SimpleNamespace(get_cookies=AsyncMock(return_value='MFA_REQUIRED'))
        api.PSEGAutoLogin=MagicMock(return_value=created)
        result=await api.login(api.LoginRequest(username='fake',password='fake',restart=True))
        self.assertTrue(result.mfa_required);pending.cleanup.assert_awaited_once()
        api.PSEGAutoLogin.assert_called_once()
    async def test_concurrent_login_only_one_browser(self):
        api=sys.modules.get('addon_api')
        if api is None:
            await self.test_login_idempotent_and_explicit_restart()
            # Imported module is retained through this test's own attribute instead below.
            sys.modules['auto_login']=browser
            spec=importlib.util.spec_from_file_location('addon_api2',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        api._mfa_session=None
        created=types.SimpleNamespace(email='fake',get_cookies=AsyncMock(return_value='MFA_REQUIRED'))
        api.PSEGAutoLogin=MagicMock(return_value=created)
        req=api.LoginRequest(username='fake',password='fake')
        results=await asyncio.gather(api.login(req),api.login(req))
        self.assertTrue(all(r.mfa_required for r in results));api.PSEGAutoLogin.assert_called_once()

class SecretLogs(unittest.TestCase):
    def test_no_auth_debug_dumps(self):
        client=(ROOT/'custom_components/psegli/psegli.py').read_text()
        browser_src=(ROOT/'addons/psegli-automation/auto_login.py').read_text()
        for forbidden in ['request_token[:20]', 'Chart setup data: %s', 'ChartData response headers: %s']:
            self.assertNotIn(forbidden,client)
        self.assertNotIn('mfa_fail_debug.html',browser_src)
        self.assertNotIn('mfa_page_debug.html',browser_src)

class SilentResume(unittest.IsolatedAsyncioTestCase):
    async def test_resume_never_uses_credentials_or_mfa(self):
        sys.modules['auto_login']=browser
        sys.modules.setdefault('uvicorn',types.ModuleType('uvicorn'))
        spec=importlib.util.spec_from_file_location('silent_api',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        fake=types.SimpleNamespace(load_storage_state=MagicMock(return_value={'cookies':[]}),setup_browser=AsyncMock(return_value=True),try_saved_session=AsyncMock(return_value=False),get_cookies=AsyncMock(),cleanup=AsyncMock())
        fake.browser=types.SimpleNamespace(close=AsyncMock())
        fake.playwright=types.SimpleNamespace(stop=AsyncMock())
        api.PSEGAutoLogin=MagicMock(return_value=fake)
        response=await api.resume_session(api.ResumeRequest(username='fake'))
        self.assertFalse(response.success);fake.get_cookies.assert_not_called()
        self.assertEqual(api.PSEGAutoLogin.call_args.kwargs['password'],'')
        fake.browser.close.assert_awaited_once();fake.playwright.stop.assert_awaited_once()
    async def test_pending_verification_is_not_replaced(self):
        sys.modules['auto_login']=browser
        spec=importlib.util.spec_from_file_location('silent_pending',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        api._mfa_session=object();api.PSEGAutoLogin=MagicMock()
        response=await api.resume_session(api.ResumeRequest(username='fake'))
        self.assertFalse(response.success);api.PSEGAutoLogin.assert_not_called()

class SilentResumeFailures(unittest.IsolatedAsyncioTestCase):
    async def test_browser_failure_cleans_up_without_login(self):
        sys.modules['auto_login']=browser
        spec=importlib.util.spec_from_file_location('silent_failure',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        fake=types.SimpleNamespace(load_storage_state=MagicMock(return_value={'cookies':[]}),setup_browser=AsyncMock(side_effect=TimeoutError()),try_saved_session=AsyncMock(),get_cookies=AsyncMock(),cleanup=AsyncMock())
        fake.browser=types.SimpleNamespace(close=AsyncMock())
        fake.playwright=types.SimpleNamespace(stop=AsyncMock())
        api.PSEGAutoLogin=MagicMock(return_value=fake)
        response=await api.resume_session(api.ResumeRequest(username='fake'))
        self.assertFalse(response.success);fake.get_cookies.assert_not_called();fake.browser.close.assert_awaited_once();fake.playwright.stop.assert_awaited_once()
    async def test_cancelled_resume_cleans_up(self):
        sys.modules['auto_login']=browser
        spec=importlib.util.spec_from_file_location('silent_cancel',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        fake=types.SimpleNamespace(load_storage_state=MagicMock(return_value={'cookies':[]}),setup_browser=AsyncMock(side_effect=asyncio.CancelledError()),cleanup=AsyncMock())
        fake.browser=types.SimpleNamespace(close=AsyncMock())
        fake.playwright=types.SimpleNamespace(stop=AsyncMock())
        api.PSEGAutoLogin=MagicMock(return_value=fake)
        with self.assertRaises(asyncio.CancelledError):
            await api.resume_session(api.ResumeRequest(username='fake'))
        fake.browser.close.assert_awaited_once();fake.playwright.stop.assert_awaited_once()

class ResumeCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_browser_close_failure_still_stops_playwright(self):
        sys.modules['auto_login']=browser
        spec=importlib.util.spec_from_file_location('silent_cleanup',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        fake=types.SimpleNamespace(load_storage_state=MagicMock(return_value=None),browser=types.SimpleNamespace(close=AsyncMock(side_effect=TimeoutError())),playwright=types.SimpleNamespace(stop=AsyncMock()))
        api.PSEGAutoLogin=MagicMock(return_value=fake)
        response=await api.resume_session(api.ResumeRequest(username='fake'))
        self.assertFalse(response.success);fake.playwright.stop.assert_awaited_once();self.assertFalse(api._auth_lock.locked())

class NavigationRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_transient_document_navigation_retries_only_read(self):
        c=browser.PSEGAutoLogin('fake','fake')
        error=type('Error',(Exception,),{'__module__':'playwright._impl._errors'})('Execution context was destroyed')
        reads=0
        async def content():
            nonlocal reads
            reads+=1
            if reads==1:
                c.page.url='https://id.myaccount.psegliny.com/oauth2'
                raise error
            return '<safe>'
        c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/login',wait_for_load_state=AsyncMock(),content=AsyncMock(side_effect=content))
        self.assertEqual(await c.settled_page_content(),'<safe>')
        self.assertEqual(c.page.content.await_count,2)
    async def test_non_navigation_error_not_retried(self):
        c=browser.PSEGAutoLogin('fake','fake')
        c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/login',wait_for_load_state=AsyncMock(),content=AsyncMock(side_effect=RuntimeError('Other browser failure')))
        with self.assertRaises(RuntimeError):await c.settled_page_content()
        self.assertEqual(c.page.content.await_count,1)
    async def test_fresh_login_skips_saved_identity(self):
        c=browser.PSEGAutoLogin('fake','fake');c.fresh=True
        c.setup_browser=AsyncMock(return_value=True);c.try_saved_session=AsyncMock();c.simulate_realistic_browsing=AsyncMock(return_value='MFA_REQUIRED');c.cleanup=AsyncMock()
        self.assertEqual(await c.get_cookies(),'MFA_REQUIRED');c.try_saved_session.assert_not_called();c.cleanup.assert_not_called()
    def test_diagnostics_never_log_exception_text(self):
        c=browser.PSEGAutoLogin('fake','fake');c.failure_stage='post_submit_document'
        with self.assertLogs('browser_retention',level='ERROR') as logs:
            c.log_safe_failure(RuntimeError('secret-bearing-provider-url?token=do-not-log'))
        self.assertNotIn('do-not-log',' '.join(logs.output));self.assertIn('RuntimeError',' '.join(logs.output))

class ServiceSchema(unittest.TestCase):
    def test_false_string_never_becomes_restart_true(self):
        import ast, voluptuous as vol
        tree=ast.parse((ROOT/'custom_components/psegli/__init__.py').read_text())
        node=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='REFRESH_COOKIE_SCHEMA' for t in n.targets))
        scope={'vol':vol};exec(compile(ast.Module(body=[node],type_ignores=[]),'schema','exec'),scope)
        schema=scope['REFRESH_COOKIE_SCHEMA']
        self.assertEqual(schema({'fresh':'false','restart':'false'}),{'fresh':False,'restart':False})
        self.assertEqual(schema({}),{'fresh':False,'restart':False})
        self.assertEqual(schema({'fresh':True,'restart':'true'}),{'fresh':True,'restart':True})
        with self.assertRaises(vol.Invalid):schema({'restart':'unclear'})
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='async_register' and len(n.args)>1 and isinstance(n.args[1],ast.Constant) and n.args[1].value=='refresh_cookie']
        self.assertEqual(len(calls),1)
        self.assertTrue(any(k.arg=='schema' and isinstance(k.value,ast.Name) and k.value.id=='REFRESH_COOKIE_SCHEMA' for k in calls[0].keywords))

class SessionDiagnostics(unittest.IsolatedAsyncioTestCase):
    def test_metadata_excludes_all_values_and_storage_keys(self):
        import json
        c=browser.PSEGAutoLogin('fake','fake')
        c.load_storage_state=MagicMock(return_value={'cookies':[{'name':'MM_SID','value':'SECRET_COOKIE','domain':'mysmartenergy.psegliny.com','path':'/SECRET_PATH','expires':1},{'name':'SECRET_NAME','value':'SECRET_OTHER','domain':'SECRET_DOMAIN','expires':-1}], 'origins':[{'origin':'SECRET_ORIGIN','localStorage':[{'name':'SECRET_KEY','value':'SECRET_VALUE'}]}]})
        d=c.saved_session_metadata();encoded=json.dumps(d)
        self.assertNotIn('SECRET',encoded);self.assertTrue(d['cookies'][0]['expired'])
        self.assertEqual(d['local_storage_entry_count'],1);self.assertFalse(d['session_storage_persisted'])
    def test_location_never_returns_provider_parameters(self):
        c=browser.PSEGAutoLogin('fake','fake')
        for url in ['https://id.myaccount.psegliny.com/SECRET_PATH?token=SECRET#SECRET','https://evil.invalid/SECRET','https://mysmartenergy.psegliny.com/Dashboard?code=SECRET']:
            c.page=types.SimpleNamespace(url=url);self.assertNotIn('SECRET',c.safe_page_location())
    async def test_saved_probe_bootstraps_account_before_widget(self):
        c=browser.PSEGAutoLogin('fake','fake');c.load_storage_state=MagicMock(return_value={'cookies':[],'origins':[]})
        c.page=types.SimpleNamespace(url='https://id.myaccount.psegliny.com/oauth2/SECRET?token=SECRET',goto=AsyncMock(),wait_for_url=AsyncMock())
        c.wait_for_verified_dashboard=AsyncMock(return_value=False)
        self.assertFalse(await c.try_saved_session())
        self.assertEqual(c.page.goto.await_count,3)
        self.assertEqual([call.args[0] for call in c.page.goto.await_args_list], [c.final_dashboard,c.login_page_url,c.mysmartenergy_redirect])
        self.assertEqual(c.resume_diagnostics['redirect_location'],'identity_provider')
        self.assertNotIn('SECRET',str(c.resume_diagnostics))
    async def test_probe_exception_excludes_exception_message(self):
        c=browser.PSEGAutoLogin('fake','fake');c.load_storage_state=MagicMock(return_value={'cookies':[],'origins':[]})
        c.page=types.SimpleNamespace(goto=AsyncMock(side_effect=TimeoutError('SECRET_URL')))
        self.assertFalse(await c.try_saved_session());self.assertEqual(c.resume_diagnostics['exception'],'TimeoutError')
        self.assertNotIn('SECRET',str(c.resume_diagnostics))
    async def test_inspect_launches_no_browser_and_preserves_pending(self):
        sys.modules['auto_login']=browser
        spec=importlib.util.spec_from_file_location('session_inspect',ROOT/'addons/psegli-automation/run.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        fake=types.SimpleNamespace(saved_session_metadata=MagicMock(return_value={'saved_state_available':False}),setup_browser=AsyncMock())
        api.PSEGAutoLogin=MagicMock(return_value=fake);pending=object();api._mfa_session=pending
        self.assertEqual(await api.inspect_session(api.ResumeRequest(username='fake')),{'saved_state_available':False})
        fake.setup_browser.assert_not_called();self.assertIs(api._mfa_session,pending)

class MalformedDiagnosticState(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_nested_state_never_aborts_authentication(self):
        for state in [{'cookies':[None], 'origins':[]}, {'cookies':[], 'origins':[None]}, {'cookies':[], 'origins':[{'localStorage':None}]}, {'cookies':None,'origins':[]}]:
            with self.subTest(state=state):
                c=browser.PSEGAutoLogin('fake','fake');c.load_storage_state=MagicMock(return_value=state)
                self.assertIn('metadata_status',c.saved_session_metadata())
                c.page=types.SimpleNamespace(url=c.final_dashboard,goto=AsyncMock())
                c.finalize_session=AsyncMock(return_value=True)
                self.assertTrue(await c.try_saved_session())
                c.finalize_session.assert_awaited_once()
    def test_metadata_extraction_failure_is_fixed_fallback(self):
        c=browser.PSEGAutoLogin('fake','fake');c.load_storage_state=MagicMock(side_effect=RuntimeError('SECRET'))
        self.assertEqual(c.saved_session_metadata(),{'saved_state_available':False,'metadata_status':'unavailable'})
