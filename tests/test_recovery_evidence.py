"""Offline ASGI HTTP -> actual HA HTTP helper; no socket/browser/provider."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from test_primary_runtime_boundary import real_browser_module
from test_primary_recovery import recovery, primary
from test_direct_verify import m as direct
import test_integration_recovery as integration_tests
import test_session_concurrency as session_tests
import test_manual_mfa_boundary as manual_tests

ADDON = Path(__file__).resolve().parents[1] / 'addons/psegli-automation'

async def http_post(app, path, payload):
    """Drive real FastAPI routing, validation and response JSON, not endpoint return mocks."""
    messages = []
    sent = False
    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': json.dumps(payload).encode(), 'more_body': False}
        await asyncio.Event().wait()
    async def send(message):
        messages.append(message)
    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
               'method': 'POST', 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
               'query_string': b'', 'headers': [(b'content-type', b'application/json')],
               'client': ('offline', 1), 'server': ('offline', 80), 'root_path': ''}, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return status, json.loads(body)

class EvidenceBoundary(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration_tests.RecoveryHTTP.asyncSetUp
    def api(self, browser):
        stub = types.ModuleType('auto_login')
        stub.PSEGAutoLogin = MagicMock(return_value=browser)
        stub.get_fresh_cookies = AsyncMock()
        with patch.dict(sys.modules, {'auto_login': stub, 'uvicorn': types.ModuleType('uvicorn')}), patch.object(sys, 'path', [str(ADDON), *sys.path]):
            spec = importlib.util.spec_from_file_location('evidence_api', ADDON / 'run.py')
            api = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(api)
        return api

    async def helper_http(self, api, method='recover_session', callback=None):
        owner = self
        class Request:
            async def __aenter__(self):
                self.status, self.payload = await http_post(api.app, self.path, self.payload)
                owner.last_http_payload = self.payload
                return self
            async def __aexit__(self, *args): pass
            async def json(self): return self.payload
        class Session:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            def post(self, url, **kwargs):
                owner.posts += 1
                request = Request()
                request.path = {'resume_saved_session': '/session/resume', 'recover_session': '/session/recover', 'get_fresh_cookies': '/login', 'complete_mfa_login': '/login/mfa'}[method]
                request.payload = kwargs['json']
                return request
        self.posts = 0
        with patch.object(self.module.aiohttp, 'ClientSession', Session), patch.object(self.module, 'check_addon_health', AsyncMock(return_value=True)):
            if callback:
                return await callback()
            args = ('private-user',) if method == 'resume_saved_session' else ('private-user', 'PRIVATE-PASSWORD')
            return await getattr(self.module, method)(*args)

    async def test_failed_recovery_crosses_real_http_and_is_logged_without_secrets(self):
        browser = types.SimpleNamespace(setup_browser=AsyncMock(return_value=True), cleanup=AsyncMock())
        api = self.api(browser)
        async def stop(browser):
            browser.recovery_diagnostics = {'stage': 'human_action_required', 'credential_clicks': True,
                'credential_post_observed': 'PRIVATE-COOKIE', 'credential_response_completed': False,
                'error': 'PRIVATE-PASSWORD', 'PRIVATE-KEY': 'PRIVATE-OTP'}
            return False
        with tempfile.TemporaryDirectory() as tmp:
            gate = types.SimpleNamespace(RecoveryGate=lambda username: recovery.RecoveryGate(username, tmp))
            with patch.dict(sys.modules, {'recovery': gate, 'primary_recovery': types.SimpleNamespace(primary_attempt=stop)}):
                with self.assertLogs(self.module.logger, level='WARNING') as logs:
                    self.assertIsNone(await self.helper_http(api))
                output = str(logs.output)
                self.assertIn('human_action_required', output)
                self.assertIn('correlation_id', output)
                self.assertNotIn('PRIVATE-', output)
                self.assertNotIn('private-user', output)
                self.assertEqual(self.posts, 1)

    async def test_busy_pending_and_gate_block_are_explicit_before_browser(self):
        api = self.api(None)
        request = {'username': 'private-user', 'password': 'PRIVATE-PASSWORD'}
        for path in ['/session/recover', '/session/resume']:
            await api._auth_lock.acquire()
            try:
                _, result = await http_post(api.app, path, request)
            finally: api._auth_lock.release()
            self.assertEqual(result['diagnostics']['reason'], 'authentication_busy')
            api._mfa_session = object()
            _, result = await http_post(api.app, path, request)
            self.assertEqual(result['diagnostics']['reason'], 'verification_pending')
            api._mfa_session = None
        with tempfile.TemporaryDirectory() as tmp:
            gate = recovery.RecoveryGate('private-user', tmp)
            gate.reserve()
            with patch.dict(sys.modules, {'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate), 'primary_recovery': primary}):
                _, result = await http_post(api.app, '/session/recover', request)
            self.assertEqual(result['diagnostics']['reason'], 'gate_blocked')
        api.PSEGAutoLogin.assert_not_called()

    async def test_manual_cookie_without_protected_data_is_denied_without_persistence(self):
        real = manual_tests.browser
        browser = real.PSEGAutoLogin('private-user', 'PRIVATE-PASSWORD')
        browser.fresh = True
        browser.setup_browser = AsyncMock(return_value=True)
        browser.page = manual_tests.DOMPage('redirect')
        browser.cleanup = AsyncMock()
        browser.rearm_after_manual = AsyncMock()
        original_wait = browser.wait_for_verified_dashboard
        browser.wait_for_verified_dashboard = lambda: original_wait(timeout=0.01)
        response = types.SimpleNamespace(status=403, url=direct.ORIGIN+'/Dashboard/ChartData', json=AsyncMock())
        browser.context = types.SimpleNamespace(request=types.SimpleNamespace(get=AsyncMock(return_value=response)),
            cookies=AsyncMock(return_value=[{'name': 'MM_SID', 'value': 'PRIVATE-COOKIE'}]),
            storage_state=AsyncMock(return_value={'cookies': [], 'origins': []}))
        api = self.api(browser)
        with tempfile.TemporaryDirectory() as tmp:
            browser.state_path = Path(tmp) / 'sessions/state.json'
            gate = recovery.RecoveryGate('private-user', tmp)
            gate.reserve()
            real_sleep = asyncio.sleep
            async def fast_sleep(delay):
                await real_sleep(0)
            with patch.object(sys, 'path', [str(ADDON), *sys.path]), patch.object(real.asyncio, 'sleep', fast_sleep), patch.dict(sys.modules, {'direct_verify': direct, 'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate)}):
                # Actual HA refresh must reject the denied result before
                # candidate validation, cookie replacement or usage import.
                harness = session_tests.SessionConcurrency(methodName='runTest')
                await harness.asyncSetUp()
                try:
                    previous_cookie = harness.entry.data['cookie']
                    harness.module.get_fresh_cookies = self.module.get_fresh_cookies
                    harness.module.check_addon_health = AsyncMock(return_value=True)
                    async def refresh():
                        await harness.handlers['refresh_cookie'](types.SimpleNamespace(data={}))
                    with self.assertLogs(self.module.logger, level='WARNING') as logs:
                        await self.helper_http(api, 'get_fresh_cookies', callback=refresh)
                    self.assertIn('Addon login failed', str(logs.output))
                    self.assertNotIn('PRIVATE-', str(logs.output))
                    self.assertEqual(harness.entry.data['cookie'], previous_cookie)
                    harness.client._test_connection_sync.assert_not_called()
                    harness.module.async_import_usage.assert_not_awaited()
                finally:
                    await harness.asyncTearDown()
                    harness.doCleanups()
                result = self.last_http_payload
            self.assertFalse(result['success'])
            self.assertIsNone(result['cookies'])
            browser.rearm_after_manual.assert_not_awaited()
            self.assertEqual(gate.read()['state'], 'manual_required')
            self.assertFalse(browser.state_path.exists())
            browser.context.storage_state.assert_not_awaited()
            self.assertEqual(browser.page.events.count('login'), 1)
            self.assertFalse(set(browser.page.events) & {'footer', 'factor', 'send', 'otp_fill'})
            self.assertGreaterEqual(browser.context.request.get.await_count, 1)
            response.json.assert_not_awaited()

    async def test_verified_manual_gate_write_failure_is_not_verification_failure(self):
        browser = real_browser_module().PSEGAutoLogin('private-user', 'PRIVATE-PASSWORD')
        browser.finalize_session = AsyncMock(return_value=True)
        verifier = types.SimpleNamespace(protected=AsyncMock(return_value=True))
        gate = types.SimpleNamespace(verified=MagicMock(side_effect=OSError('PRIVATE-PASSWORD')))
        with patch.object(sys, 'path', [str(ADDON), *sys.path]), patch.dict(sys.modules, {'direct_verify': types.SimpleNamespace(DirectVerifier=lambda: verifier), 'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate)}):
            await browser.rearm_after_manual()
        browser.finalize_session.assert_awaited_once()
        gate.verified.assert_called_once()
        self.assertEqual(browser.manual_rearm_diagnostics['reason'], 'gate_write_failed')
        self.assertEqual(browser.manual_rearm_diagnostics['outcome'], 'unknown')
        self.assertNotIn('PRIVATE-', str(browser.manual_rearm_diagnostics))

    async def test_resume_denial_and_timeout_cross_http_helper(self):
        for failure in (False, TimeoutError('PRIVATE-URL?token=PRIVATE-COOKIE')):
            browser = types.SimpleNamespace(load_storage_state=MagicMock(return_value=True),
                setup_browser=AsyncMock(return_value=True), try_saved_session=AsyncMock(return_value=False),
                browser=None, playwright=None, resume_diagnostics={'stage': 'account_sso_bootstrap',
                    'bootstrap_evidence': {'password_form_present': 'PRIVATE-PASSWORD'},
                    'exception': 'PRIVATE-URL', 'stage_injected': 'PRIVATE-COOKIE'})
            if isinstance(failure, Exception): browser.try_saved_session.side_effect = failure
            api = self.api(browser)
            with self.assertLogs(self.module.logger, level='WARNING') as logs:
                self.assertIsNone(await self.helper_http(api, 'resume_saved_session'))
            output = str(logs.output)
            self.assertIn('timeout' if failure else 'saved_session_rejected', output)
            self.assertIn('account_sso_bootstrap', output)
            self.assertIn(self.last_http_payload['diagnostics']['correlation_id'], output)
            self.assertIn(self.last_http_payload['diagnostics']['server_time_utc'], output)
            self.assertNotIn('PRIVATE-', output)
            self.assertEqual(self.posts, 1)

    async def test_recovery_timeout_and_verified_gate_write_error_cross_http(self):
        for fail_write in (False, True):
            browser = types.SimpleNamespace(setup_browser=AsyncMock(return_value=True),
                format_cookies_for_api=MagicMock(return_value='PRIVATE-COOKIE'), cleanup=AsyncMock())
            api = self.api(browser)
            async def attempt(browser):
                browser.recovery_diagnostics = {'stage': 'verified' if fail_write else 'credential_completion_wait'}
                if not fail_write: raise TimeoutError('PRIVATE-PASSWORD')
                return True
            with tempfile.TemporaryDirectory() as tmp:
                gate = recovery.RecoveryGate('private-user', tmp)
                if fail_write: gate.verified = MagicMock(side_effect=OSError('PRIVATE-PASSWORD'))
                with patch.dict(sys.modules, {'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate),
                        'primary_recovery': types.SimpleNamespace(primary_attempt=attempt)}):
                    with self.assertLogs(self.module.logger, level='WARNING') as logs:
                        self.assertIsNone(await self.helper_http(api))
                diagnostics = self.last_http_payload['diagnostics']
                self.assertEqual(diagnostics['reason'], 'gate_write_failed' if fail_write else 'timeout')
                self.assertEqual(diagnostics['stage'], 'gate_write' if fail_write else 'credential_completion_wait')
                self.assertEqual(diagnostics['outcome'], 'unknown')
                self.assertEqual(gate.read()['state'], 'manual_required')
                self.assertNotIn('PRIVATE-', str(logs.output))
                self.assertFalse(api._auth_lock.locked())
                browser.cleanup.assert_awaited_once()

    async def test_unknown_payload_redaction_at_actual_ha_http_helper(self):
        for method in ('recover_session', 'resume_saved_session', 'complete_mfa_login', 'get_fresh_cookies'):
            payload = {'success': False, 'error': 'PRIVATE-PASSWORD', 'cookies': 'PRIVATE-COOKIE',
                'diagnostics': {'event': 'PRIVATE-USER', 'reason': 'PRIVATE-PASSWORD',
                    'stage': ['PRIVATE-OTP'], 'outcome': True, 'credential_clicks': True,
                    'credential_post_observed': 1, 'credential_response_completed': 'PRIVATE-COOKIE',
                    'server_time_utc': 'PRIVATE-TIME', 'correlation_id': 'PRIVATE-ID',
                    'PRIVATE-KEY': 'PRIVATE-VALUE'}}
            response = types.SimpleNamespace(status=200, json=AsyncMock(return_value=payload), text=AsyncMock(return_value='PRIVATE-BODY'))
            context = MagicMock(__aenter__=AsyncMock(return_value=response), __aexit__=AsyncMock())
            session = MagicMock(); session.post.return_value = context
            factory = MagicMock(); factory.return_value.__aenter__ = AsyncMock(return_value=session)
            with patch.object(self.module.aiohttp, 'ClientSession', factory), patch.object(self.module, 'check_addon_health', AsyncMock(return_value=True)), self.assertLogs(self.module.logger, level='WARNING') as logs:
                args = ('PRIVATE-OTP',) if method == 'complete_mfa_login' else (('private-user',) if method == 'resume_saved_session' else ('private-user', 'PRIVATE-PASSWORD'))
                self.assertIsNone(await getattr(self.module, method)(*args))
            self.assertNotIn('PRIVATE-', str(logs.output))
            self.assertIn('diagnostics_unavailable', str(logs.output))
            session.post.assert_called_once()
            response.text.assert_not_awaited()

    async def test_manual_cancellation_propagates_without_gate_write(self):
        browser = real_browser_module().PSEGAutoLogin('private-user', 'PRIVATE-PASSWORD')
        browser.context = object()
        verifier = types.SimpleNamespace(protected=AsyncMock(side_effect=asyncio.CancelledError()))
        gate = types.SimpleNamespace(verified=MagicMock())
        with patch.dict(sys.modules, {'direct_verify': types.SimpleNamespace(DirectVerifier=lambda: verifier),
                'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate)}):
            with self.assertRaises(asyncio.CancelledError): await browser.rearm_after_manual()
        gate.verified.assert_not_called()

    async def test_verified_manual_http_retains_success_but_distinguishes_gate_write_failure(self):
        chart = {'Data': {'series': [{'name': 'Meter', 'type': 'column', 'data': [{'x': 1794614400000, 'y': 1}]}]}}
        for fail_write in (False, True):
            real = manual_tests.browser
            browser = real.PSEGAutoLogin('private-user', 'PRIVATE-PASSWORD')
            browser.fresh = True
            browser.setup_browser = AsyncMock(return_value=True)
            browser.cleanup = AsyncMock()
            browser.page = manual_tests.DOMPage('redirect')
            response = types.SimpleNamespace(status=200, url=direct.ORIGIN+'/Dashboard/ChartData', json=AsyncMock(return_value=chart))
            get = AsyncMock(return_value=response)
            browser.context = types.SimpleNamespace(request=types.SimpleNamespace(get=get),
                cookies=AsyncMock(return_value=[{'name': 'MM_SID', 'value': 'PRIVATE-COOKIE'}]),
                storage_state=AsyncMock(return_value={'cookies': [{'name': 'MM_SID', 'value': 'PRIVATE-COOKIE'}], 'origins': []}))
            api = self.api(browser)
            with tempfile.TemporaryDirectory() as tmp:
                browser.state_path = Path(tmp) / 'sessions/state.json'
                gate = recovery.RecoveryGate('private-user', tmp)
                gate.reserve()
                if fail_write: gate.verified = MagicMock(side_effect=OSError('PRIVATE-ERROR'))
                with patch.object(real.asyncio, 'sleep', AsyncMock()), patch.dict(sys.modules,
                        {'direct_verify': direct, 'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate)}), self.assertLogs(self.module.logger, level='INFO') as logs:
                    self.assertEqual(await self.helper_http(api, 'get_fresh_cookies'), 'MM_SID=PRIVATE-COOKIE')
                diagnostics = self.last_http_payload['diagnostics']
                self.assertEqual(diagnostics['reason'], 'gate_write_failed' if fail_write else 'verified')
                self.assertEqual(diagnostics['outcome'], 'unknown' if fail_write else 'verified')
                self.assertIn(diagnostics['correlation_id'], str(logs.output))
                self.assertNotIn('PRIVATE-', str(logs.output))
                self.assertEqual(gate.read()['state'], 'manual_required' if fail_write else 'ready')
                if not fail_write: self.assertFalse(gate.reserve())  # cooldown not relaxed
                self.assertEqual(get.await_count, 2)  # readiness and manual rearm each finalize


    async def test_typed_document_stop_survives_actual_controller_http_and_ha(self):
        import test_primary_recovery as flow
        for category, stage in [('otp','human_action_required'), ('factor','human_action_required'),
                                ('captcha','human_action_required'), ('auth_error','authentication_error'),
                                ('generic_alert','document_unclassified'), ('unknown','document_unclassified')]:
            with self.subTest(category=category), tempfile.TemporaryDirectory() as tmp:
                browser = flow.PrimaryTests().browser()
                browser.page.evaluate = AsyncMock(return_value={'matched_category':category,'form_ready':True})
                browser.setup_browser = AsyncMock(return_value=True)
                browser.cleanup = AsyncMock()
                api = self.api(browser)
                gate = recovery.RecoveryGate('private-user', tmp)
                with patch.dict(sys.modules, {'primary_recovery':primary, 'recovery':types.SimpleNamespace(RecoveryGate=lambda username:gate)}):
                    with self.assertLogs(self.module.logger, level='WARNING') as logs:
                        self.assertIsNone(await self.helper_http(api))
                details = self.last_http_payload['diagnostics']
                self.assertEqual(details['matched_category'], category)
                self.assertEqual(details['document_class'], 'identity')
                self.assertEqual(details['stage'], stage)
                self.assertEqual(details['credential_clicks'], 0)
                self.assertEqual(browser.page.clicks, 0)
                self.assertIn(category, str(logs.output))
                self.assertIn(details['operation_id'], str(logs.output))
                self.assertNotIn('PRIVATE-', str(logs.output))
                self.assertEqual(gate.read()['state'], 'manual_required')


class EvidenceContract(unittest.IsolatedAsyncioTestCase):
    def helper(self):
        spec = importlib.util.spec_from_file_location('evidence_contract', ADDON / 'recovery_evidence.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        return module

    def test_packaged_contracts_identical_and_strict(self):
        self.assertEqual((ADDON / 'recovery_evidence.py').read_bytes(),
            (ADDON.parents[1] / 'custom_components/psegli/recovery_evidence.py').read_bytes())
        module = self.helper()
        for value in (None, True, [], 'PRIVATE', 1): self.assertEqual(module.sanitize(value), {})
        for value in (True, False, 2, -1, '1', 1.0, [], {}, None):
            self.assertEqual(module.sanitize({'credential_clicks': value}), {})
        for value in (1, 0, 'true', [], {}, None):
            self.assertEqual(module.sanitize({'credential_post_observed': value}), {})
        for key in {**module.ENUMS, **module.DETAIL_ENUMS}:
            for value in ('PRIVATE-SECRET', True, 1, [], {}):
                self.assertEqual(module.sanitize({key: value}), {})
        first = module.evidence('recover', 'verified', 'verified', 'verified',
            {'reason': 'PRIVATE', 'stage': 'PRIVATE', 'correlation_id': 'PRIVATE', 'credential_clicks': 1})
        second = module.evidence('recover', 'verified')
        self.assertEqual(module.sanitize(first), first)
        self.assertNotEqual(first['correlation_id'], second['correlation_id'])
        self.assertEqual(first['reason'], 'verified')
        self.assertNotIn('PRIVATE', str(first))
        for value in ('2026-99-99T00:00:00.000000Z', '2026-12-29T00:00:00.000000Z\nPRIVATE'):
            self.assertEqual(module.sanitize({'server_time_utc': value}), {})

    async def test_protected_boolean_contract_one_request_fixed_failure_reasons(self):
        chart = {'Data': {'series': [{'name': 'Meter', 'type': 'column', 'data': [{'x': 1794614400000, 'y': 1}]}]}}
        for mode, reason in [('status', 'protected_status'), ('untrusted', 'protected_untrusted'),
                ('json', 'protected_json'), ('schema', 'protected_schema'), ('transport', 'protected_transport'), ('valid', 'verified')]:
            response = types.SimpleNamespace(status=403 if mode == 'status' else 200,
                url='https://evil.invalid/PRIVATE' if mode == 'untrusted' else direct.ORIGIN+'/Dashboard/ChartData',
                json=AsyncMock(return_value={} if mode == 'schema' else chart))
            if mode == 'json': response.json.side_effect = ValueError('PRIVATE-SECRET')
            get = AsyncMock(return_value=response)
            if mode == 'transport': get.side_effect = OSError('PRIVATE-SECRET')
            verifier = direct.DirectVerifier()
            result = await verifier.protected(types.SimpleNamespace(request=types.SimpleNamespace(get=get)))
            self.assertIs(result, mode == 'valid')
            self.assertEqual(verifier.protected_reason, reason)
            get.assert_awaited_once()
            self.assertEqual(get.call_args.args, (direct.ORIGIN+'/Dashboard/ChartData',))
            self.assertEqual(get.call_args.kwargs['timeout'], 15000)
            if mode in ('status', 'untrusted', 'transport'): response.json.assert_not_awaited()

if __name__ == '__main__': unittest.main()
