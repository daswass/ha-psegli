"""Explicit endpoint routing, locking and backward compatibility."""
import importlib.util,sys,types,unittest
from pathlib import Path
from unittest.mock import AsyncMock,MagicMock,patch
from types import SimpleNamespace
P=Path(__file__).resolve().parents[1]/'addons/psegli-automation/run.py'
# Match the app's sibling-module import path for offline source loading.
sys.path.insert(0, str(P.parent))
class EndpointTests(unittest.IsolatedAsyncioTestCase):
    def api(self):
        stub=types.ModuleType('auto_login');stub.PSEGAutoLogin=MagicMock();stub.get_fresh_cookies=AsyncMock()
        with patch.dict(sys.modules,{'auto_login':stub,'uvicorn':types.ModuleType('uvicorn')}):
            spec=importlib.util.spec_from_file_location('direct_api',P);api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        return api
    async def test_explicit_endpoint_not_primary_and_no_cookie_export(self):
        api=self.api();fake=SimpleNamespace(run=AsyncMock(return_value={'success':True,'status':'verified'}));module=types.ModuleType('direct_verify');module.DirectVerifier=MagicMock(return_value=fake)
        with patch.dict(sys.modules,{'direct_verify':module}):
            r=await api.verify_direct_usage(api.DirectVerificationRequest(username='fake',password='SECRET'))
        self.assertTrue(r['success']);api.PSEGAutoLogin.assert_not_called();self.assertNotIn('SECRET',str(r));self.assertNotIn('cookies',r)
    async def test_busy_and_pending_never_launch(self):
        api=self.api();request=api.DirectVerificationRequest(username='fake',password='fake')
        await api._auth_lock.acquire()
        self.assertEqual((await api.verify_direct_usage(request))['status'],'authentication_busy');api._auth_lock.release()
        api._mfa_session=object();self.assertEqual((await api.verify_direct_usage(request))['status'],'verification_pending')
    def test_primary_request_defaults_unchanged(self):
        api=self.api();r=api.LoginRequest(username='fake',password='fake')
        self.assertFalse(r.fresh);self.assertFalse(r.restart);self.assertEqual(r.mfa_method,'sms')
