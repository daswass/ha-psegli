"""Automatic capture must verify fresh protected data before durable export."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

spec=importlib.util.spec_from_file_location('recovery_retention',Path(__file__).with_name('test_session_retention.py'))
retention=importlib.util.module_from_spec(spec);spec.loader.exec_module(retention)
browser=retention.browser

class Capture(unittest.IsolatedAsyncioTestCase):
    async def test_protected_before_state_persistence(self):
        for protected in [False,True]:
            with tempfile.TemporaryDirectory() as tmp:
                c=browser.PSEGAutoLogin('fake','fake');c.unattended=True;c.state_path=Path(tmp)/'sessions/state.json'
                token=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fake-token'))
                c.page=types.SimpleNamespace(url=c.final_dashboard,locator=lambda _:types.SimpleNamespace(first=token))
                c.context=types.SimpleNamespace(cookies=AsyncMock(return_value=[dict(name='MM_SID',value='fake')]),storage_state=AsyncMock(return_value={'cookies':[dict(name='MM_SID',value='fake')],'origins':[]}))
                verifier=types.ModuleType('direct_verify');verifier.DirectVerifier=MagicMock(return_value=types.SimpleNamespace(protected=AsyncMock(return_value=protected)))
                with patch.dict(sys.modules,{'direct_verify':verifier}):
                    self.assertEqual(await c.capture_verified_session(),protected)
                self.assertEqual(c.state_path.exists(),protected)
                self.assertEqual(c.context.storage_state.await_count,int(protected))
    async def test_verification_cookie_rotation_or_deletion(self):
        for after in [[dict(name='MM_SID',value='rotated')],[]]:
            with tempfile.TemporaryDirectory() as tmp:
                c=browser.PSEGAutoLogin('fake','fake');c.unattended=True;c.state_path=Path(tmp)/'sessions/state.json'
                token=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fake-token'))
                c.page=types.SimpleNamespace(url=c.final_dashboard,locator=lambda _:types.SimpleNamespace(first=token))
                c.context=types.SimpleNamespace(cookies=AsyncMock(side_effect=[[dict(name='MM_SID',value='old')],after]),storage_state=AsyncMock(return_value={'cookies':after,'origins':[]}))
                verifier=types.ModuleType('direct_verify');verifier.DirectVerifier=MagicMock(return_value=types.SimpleNamespace(protected=AsyncMock(return_value=True)))
                with patch.dict(sys.modules,{'direct_verify':verifier}):self.assertEqual(await c.capture_verified_session(),bool(after))
                if after:
                    self.assertEqual(c.format_cookies_for_api(),'MM_SID=rotated')
                    self.assertNotIn('old',c.state_path.read_text())
                else:
                    self.assertFalse(c.state_path.exists());c.context.storage_state.assert_not_called()
    async def test_storage_snapshot_rotation_supplies_persisted_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=browser.PSEGAutoLogin('fake','fake');c.state_path=Path(tmp)/'sessions/state.json'
            token=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fake-token'))
            c.page=types.SimpleNamespace(url=c.final_dashboard,locator=lambda _:types.SimpleNamespace(first=token))
            old=dict(name='MM_SID',value='old',domain='mysmartenergy.psegliny.com',path='/')
            latest={**old,'value':'rotated-during-snapshot'}
            state={'cookies':[latest],'origins':[]}
            async def snapshot():
                c.context.cookies.assert_awaited_once_with([c.final_dashboard])
                return state
            c.context=types.SimpleNamespace(cookies=AsyncMock(return_value=[old]),storage_state=AsyncMock(side_effect=snapshot))
            self.assertTrue(await c.capture_verified_session())
            c.context.storage_state.assert_awaited_once_with()
            persisted=json.loads(c.state_path.read_text())
            self.assertEqual(persisted,state)
            self.assertEqual(c.target_cookies,persisted['cookies'])
            self.assertEqual(c.login_cookies,{'MM_SID':latest['value']})
            self.assertEqual(c.format_cookies_for_api(),'MM_SID='+latest['value'])

    async def test_storage_snapshot_deletion_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=browser.PSEGAutoLogin('fake','fake');c.state_path=Path(tmp)/'sessions/state.json'
            token=types.SimpleNamespace(count=AsyncMock(return_value=1),input_value=AsyncMock(return_value='fake-token'))
            c.page=types.SimpleNamespace(url=c.final_dashboard,locator=lambda _:types.SimpleNamespace(first=token))
            old=dict(name='MM_SID',value='old',domain='mysmartenergy.psegliny.com',path='/')
            async def snapshot():
                c.context.cookies.assert_awaited_once_with([c.final_dashboard])
                return {'cookies':[],'origins':[]}
            c.context=types.SimpleNamespace(cookies=AsyncMock(return_value=[old]),storage_state=AsyncMock(side_effect=snapshot))
            self.assertFalse(await c.capture_verified_session())
            c.context.storage_state.assert_awaited_once_with()
            self.assertFalse(c.state_path.exists())
            self.assertEqual(c.target_cookies,[])
            self.assertEqual(c.login_cookies,{})
            self.assertEqual(c.format_cookies_for_api(),'')

    async def test_ordinary_mode_never_legacy_stealth(self):
        c=browser.PSEGAutoLogin('fake','fake');c.unattended=True;c.setup_ordinary_browser=AsyncMock(return_value=True)
        with patch.object(browser,'async_playwright',side_effect=AssertionError('legacy setup called')):
            self.assertTrue(await c.setup_browser())
        c.setup_ordinary_browser.assert_awaited_once()
    async def test_manual_protected_success_only_rearms(self):
        for protected in [False,True]:
            c=browser.PSEGAutoLogin('fake','fake');c.context=object()
            c.finalize_session=AsyncMock(return_value=protected)
            gate=MagicMock();record=types.ModuleType('recovery');record.RecoveryGate=MagicMock(return_value=gate)
            with patch.dict(sys.modules,{'recovery':record}):await c.rearm_after_manual()
            c.finalize_session.assert_awaited_once()
            self.assertEqual(gate.verified.call_count,int(protected))
