"""Finite precredential error evidence across actual primary flow and ASGI HTTP."""
import asyncio
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch
from aiohttp import web
import test_primary_recovery as flow_tests
import test_recovery_evidence as evidence_tests
from test_primary_recovery import primary, recovery
from test_recovery_evidence import http_post

# Emulate only driver exception identity; no browser dependency needed by suite.
def driver_error(message, name='Error'):
    return type(name, (Exception,), {'__module__': 'playwright._impl._errors'})(message)

class PrecredentialEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_primary_http_categories_and_persistent_gate(self):
        cases = [
            ('initial_goto', driver_error('PRIVATE timeout', 'TimeoutError'), 'timeout'),
            ('initial_goto', driver_error('net::ERR_ABORTED PRIVATE'), 'navigation'),
            ('human_action_inspection', driver_error('Execution context was destroyed PRIVATE'), 'navigation'),
            ('human_action_inspection', driver_error('strict mode violation PRIVATE'), 'locator_ambiguity'),
            ('human_action_inspection', driver_error('Target page, context or browser has been closed PRIVATE'), 'page_closed'),
            ('account_location_inspection', ValueError('PRIVATE'), 'inspection_exception'),
            ('credential_form_inspection', driver_error('PRIVATE strict mode violation'), 'locator_ambiguity'),
            ('credential_fill', driver_error('PRIVATE', 'TimeoutError'), 'timeout'),
        ]
        for step, exception, category in cases:
            with self.subTest(step=step, category=category), tempfile.TemporaryDirectory() as tmp:
                browser = flow_tests.PrimaryTests().browser()
                browser.setup_browser = AsyncMock(return_value=True)
                browser.cleanup = AsyncMock()
                if step == 'initial_goto':
                    browser.page.goto = AsyncMock(side_effect=exception)
                    failure_patch = patch.object(primary, 'human_action', wraps=primary.human_action)
                elif step == 'account_location_inspection':
                    browser.is_account_dashboard = lambda url: (_ for _ in ()).throw(exception)
                    failure_patch = patch.object(primary, 'human_action', wraps=primary.human_action)
                elif step in {'credential_form_inspection', 'credential_fill'}:
                    original_locator = browser.page.locator
                    def locate(selector):
                        result = original_locator(selector)
                        if 'one-time-code' not in selector:
                            if step == 'credential_form_inspection':
                                result.first.count = AsyncMock(side_effect=exception)
                            else:
                                result.first.fill = AsyncMock(side_effect=exception)
                        return result
                    browser.page.locator = locate
                    failure_patch = patch.object(primary, 'human_action', wraps=primary.human_action)
                else:
                    failure_patch = patch.object(primary, 'human_action', side_effect=exception)
                api = evidence_tests.EvidenceBoundary().api(browser)
                gate = recovery.RecoveryGate('fixture-user', tmp)
                with patch.dict(sys.modules, {'primary_recovery': primary, 'recovery': types.SimpleNamespace(RecoveryGate=lambda username: gate)}), failure_patch:
                    status, result = await http_post(api.app, '/session/recover', {'username':'fixture-user','password':'SECRET'})
                    self.assertEqual(status, 200)
                    self.assertFalse(result['success'])
                    evidence = result['diagnostics']
                    self.assertEqual(evidence.get('precredential_step'), step)
                    self.assertEqual(evidence.get('precredential_error'), category)
                    self.assertEqual(evidence['credential_clicks'], 0)
                    self.assertFalse(evidence['credential_post_observed'])
                    self.assertNotIn('PRIVATE', str(result))
                    self.assertNotIn('SECRET', str(result))
                    self.assertFalse(browser.page.fills)
                    browser.cleanup.assert_awaited_once()
                    self.assertFalse(api._auth_lock.locked())
                    _, again = await http_post(api.app, '/session/recover', {'username':'fixture-user','password':'SECRET'})
                    self.assertEqual(again['diagnostics']['reason'], 'gate_blocked')
                    browser.setup_browser.assert_awaited_once()
                    self.assertEqual(recovery.RecoveryGate('fixture-user', tmp).read()['state'], 'manual_required')

    async def test_cancellation_remains_cancellation(self):
        browser = flow_tests.PrimaryTests().browser()
        browser.page.goto = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await primary.primary_attempt(browser)
        self.assertNotIn('precredential_error', browser.recovery_diagnostics)
        self.assertFalse(browser.page.listeners)

    async def test_http_to_ha_helper_preserves_only_allowlisted_details(self):
        harness = evidence_tests.EvidenceBoundary(methodName="runTest")
        await harness.asyncSetUp()
        self.addCleanup(harness.doCleanups)
        browser = flow_tests.PrimaryTests().browser()
        browser.setup_browser = AsyncMock(return_value=True)
        browser.cleanup = AsyncMock()
        browser.page.goto = AsyncMock(side_effect=driver_error("PRIVATE net::ERR_ABORTED"))
        api = harness.api(browser)
        requests = []
        async def handle(request):
            requests.append(request.path)
            status, body = await http_post(api.app, request.path, await request.json())
            return web.json_response(body, status=status)
        local = web.Application()
        local.router.add_post("/session/recover", handle)
        runner = web.AppRunner(local)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        harness.module.get_addon_base_url = AsyncMock(return_value=f"http://127.0.0.1:{port}")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {
                "primary_recovery": primary,
                "recovery": types.SimpleNamespace(RecoveryGate=lambda username: recovery.RecoveryGate(username, tmp))}):
            with patch.object(harness.module, "check_addon_health", AsyncMock(return_value=True)):
                with self.assertLogs(harness.module.logger, level="WARNING") as logs:
                    self.assertIsNone(await harness.module.recover_session("fixture-user", "fixture-password"))
        self.assertEqual(requests, ["/session/recover"])
        output = str(logs.output)
        self.assertIn("initial_goto", output)
        self.assertIn("navigation", output)
        self.assertNotIn("PRIVATE", output)
        self.assertNotIn("private-user", output)

    async def test_postsubmission_errors_are_not_precredential(self):
        browser = flow_tests.PrimaryTests().browser()
        browser.page.get_by_role = lambda *args, **kwargs: browser.page.bind(types.SimpleNamespace(
            count=AsyncMock(return_value=1), click=AsyncMock(side_effect=driver_error("PRIVATE"))))
        with self.assertRaises(Exception):
            await primary.primary_attempt(browser)
        self.assertEqual(browser.recovery_diagnostics["credential_clicks"], 1)
        self.assertNotIn("precredential_error", browser.recovery_diagnostics)
        self.assertFalse(browser.page.listeners)
        browser = flow_tests.PrimaryTests().browser()
        browser.is_account_dashboard = lambda url: True
        browser.wait_for_verified_dashboard = AsyncMock(side_effect=driver_error("PRIVATE"))
        with self.assertRaises(Exception):
            await primary.primary_attempt(browser)
        self.assertEqual(browser.recovery_diagnostics["stage"], "energy_redirect")
        self.assertNotIn("precredential_error", browser.recovery_diagnostics)
        self.assertFalse(browser.page.listeners)

    def test_generic_errors_do_not_spoof_driver_categories(self):
        self.assertEqual(primary.precredential_error_category(ValueError(
            "strict mode violation net::ERR_ABORTED PRIVATE")), "inspection_exception")

    def test_contract_rejects_unknown_or_nonexact_values(self):
        import recovery_evidence as contract
        for value in ['PRIVATE', {}, True, 1, None]:
            self.assertNotIn('precredential_error', contract.sanitize({'precredential_error':value}))
            self.assertNotIn('precredential_step', contract.sanitize({'precredential_step':value}))
        self.assertEqual(contract.sanitize({'precredential_step':'initial_goto','precredential_error':'navigation'}),
                         {'precredential_step':'initial_goto','precredential_error':'navigation'})
