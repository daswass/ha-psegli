"""Offline HA recovery policy, HTTP contract and options-flow coverage."""
import ast
import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import voluptuous as vol
from test_session_concurrency import SessionConcurrency

ROOT = Path(__file__).parents[1] / 'custom_components/psegli'


class RecoveryLifecycle(SessionConcurrency):
    async def test_default_disabled_and_explicit_false_never_recover(self):
        self.client._test_connection_sync.side_effect = self.module.InvalidAuth()
        for options in [{}, {'allow_credential_recovery': False}]:
            self.entry.options = options
            await self.hass.tick(None)
        self.assertEqual(self.module.resume_saved_session.await_count, 2)
        self.module.recover_session.assert_not_awaited()
        self.module.get_fresh_cookies.assert_not_awaited()

    async def test_opt_in_resumes_first_then_recovers_primary(self):
        self.entry.options = {'allow_credential_recovery': True}
        order = []
        async def resume(username):
            order.append('resume')
            return None
        async def recover(username, password):
            order.append('recover')
            return 'MM_SID=recovered'
        self.module.resume_saved_session.side_effect = resume
        self.module.recover_session.side_effect = recover
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        await self.hass.tick(None)
        self.assertEqual(order, ['resume', 'recover'])
        self.module.recover_session.assert_awaited_once_with('fake', 'fake')
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=recovered')
        self.module.get_fresh_cookies.assert_not_awaited()

    async def test_saved_resume_success_does_not_use_credentials(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.module.resume_saved_session.return_value = 'MM_SID=resumed'
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        await self.hass.tick(None)
        self.module.recover_session.assert_not_awaited()

    async def test_rejected_saved_candidate_can_recover(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.module.resume_saved_session.return_value = 'MM_SID=rejected'
        self.module.recover_session.return_value = 'MM_SID=recovered'
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), self.module.InvalidAuth(), True]
        await self.hass.tick(None)
        self.module.recover_session.assert_awaited_once()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=recovered')

    async def test_uncertain_recovery_never_falls_back_to_login(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.client._test_connection_sync.side_effect = self.module.InvalidAuth()
        await self.hass.tick(None)
        self.module.recover_session.assert_awaited_once()
        self.module.get_fresh_cookies.assert_not_awaited()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')

    async def test_changed_policy_or_credentials_during_resume_skips_recovery(self):
        for change in ['opt_out', 'credentials', 'new_key']:
            self.entry.options = {'allow_credential_recovery': True}
            self.client._test_connection_sync.side_effect = self.module.InvalidAuth()
            async def resume(*args):
                if change == 'opt_out':
                    self.entry.options = {'allow_credential_recovery': False}
                elif change == 'credentials':
                    self.entry.data = {**self.entry.data, 'password': 'different'}
                else:
                    self.entry.data = {**self.entry.data, 'new_setting': True}
                return None
            self.module.resume_saved_session.side_effect = resume
            await self.hass.tick(None)
        self.module.recover_session.assert_not_awaited()

    async def test_late_recovery_cannot_overwrite_opt_out_or_credentials(self):
        for change in ['opt_out', 'credentials']:
            self.entry.options = {'allow_credential_recovery': True}
            self.client._test_connection_sync.side_effect = self.module.InvalidAuth()
            async def recover(*args):
                if change == 'opt_out':
                    self.entry.options = {'allow_credential_recovery': False}
                else:
                    self.entry.data = {**self.entry.data, 'username': 'new-primary'}
                return 'MM_SID=stale'
            self.module.recover_session.side_effect = recover
            await self.hass.tick(None)
            self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')
            self.assertEqual(self.client.cookie, 'MM_SID=seed')


class RecoveryHTTP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Load real helper module in an inert package, never the HA initializer.
        package = types.ModuleType('_recovery_http')
        package.__path__ = [str(ROOT)]
        self.patch = patch.dict(sys.modules, {'_recovery_http': package})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        spec = importlib.util.spec_from_file_location('_recovery_http.auto_login', ROOT / 'auto_login.py')
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.module.get_addon_base_url = AsyncMock(return_value='http://offline.invalid:8000')

    async def test_contract_and_failures_are_one_post_without_redirect_or_retry(self):
        for status, payload in [(200, {'success': True, 'cookies': 'MM_SID=fake'}),
                                (503, {}), (200, {'success': False}), (200, []),
                                (200, {'success': True, 'cookies': {}}),
                                (200, {'success': True, 'cookies': ' '}),
                                (200, {'mfa_required': True})]:
            response = AsyncMock(status=status)
            response.json.return_value = payload
            context = MagicMock()
            context.__aenter__ = AsyncMock(return_value=response)
            session = MagicMock()
            session.post.return_value = context
            factory = MagicMock()
            factory.return_value.__aenter__ = AsyncMock(return_value=session)
            with patch.object(self.module.aiohttp, 'ClientSession', factory):
                result = await self.module.recover_session('primary', 'not-real')
            self.assertEqual(result, 'MM_SID=fake' if payload == {'success': True, 'cookies': 'MM_SID=fake'} else None)
            session.post.assert_called_once_with(
                'http://offline.invalid:8000/session/recover',
                json={'username': 'primary', 'password': 'not-real'},
                timeout=self.module.LOGIN_TIMEOUT, allow_redirects=False)

    async def test_timeout_http_and_json_errors_are_safe(self):
        for failure in [TimeoutError('private secret'), ValueError('private body')]:
            factory = MagicMock()
            factory.return_value.__aenter__.side_effect = failure
            with patch.object(self.module.aiohttp, 'ClientSession', factory), self.assertLogs(self.module.logger, level='WARNING') as logs:
                self.assertIsNone(await self.module.recover_session('primary', 'not-real'))
            self.assertNotIn('private', str(logs.output))
            factory.assert_called_once()


class OptionsPolicy(unittest.IsolatedAsyncioTestCase):
    def flow(self, options=None):
        tree = ast.parse((ROOT / 'config_flow.py').read_text())
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'PSEGLIOptionsFlow')
        login = AsyncMock(return_value='MFA_REQUIRED')
        env = dict(config_entries=types.SimpleNamespace(OptionsFlow=object), vol=vol,
                   CONF_COOKIE='cookie', CONF_USERNAME='username', CONF_PASSWORD='password',
                   CONF_MFA_METHOD='mfa_method', CONF_ALLOW_CREDENTIAL_RECOVERY='allow_credential_recovery',
                   FlowResult=dict, get_fresh_cookies=login, MFA_REQUIRED='MFA_REQUIRED',
                   InvalidAuth=RuntimeError, _LOGGER=MagicMock())
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<offline-options>', 'exec'), env)
        flow = env['PSEGLIOptionsFlow']()
        flow.config_entry = types.SimpleNamespace(data={'username': 'fake', 'password': 'fake'}, options=options or {})
        flow.hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_update_entry=MagicMock()))
        flow.async_create_entry = lambda **kwargs: kwargs
        flow.async_show_form = lambda **kwargs: kwargs
        return flow, login

    async def test_opt_in_and_opt_out_saved_without_auth_preserving_other_options(self):
        for enabled in [True, False]:
            flow, login = self.flow({'other_option': 42})
            result = await flow.async_step_init({'allow_credential_recovery': enabled})
            self.assertEqual(result['data'], {'other_option': 42, 'allow_credential_recovery': enabled})
            login.assert_not_awaited()
            flow.hass.config_entries.async_update_entry.assert_not_called()

    async def test_default_false_and_explicit_manual_action(self):
        flow, login = self.flow()
        self.assertIs(flow._get_options_schema()({})['allow_credential_recovery'], False)
        await flow.async_step_init({})
        login.assert_not_awaited()
        result = await flow.async_step_init({'refresh_session': True, 'allow_credential_recovery': True})
        self.assertEqual(result['step_id'], 'mfa')
        login.assert_awaited_once()
        self.assertEqual(flow._saved_options(), {'allow_credential_recovery': True})
