"""Opt-in real Chromium harness calling the actual Python primary controller.
Run with PSEG_BROWSER_TESTS=1; all browser traffic is fulfilled locally in-process.
"""
import asyncio
import importlib.util
import json
import tempfile
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ADDON = Path(__file__).resolve().parents[1] / 'addons/psegli-automation'
sys.path.insert(0, str(ADDON))
import primary_recovery as primary


@unittest.skipUnless(os.environ.get('PSEG_BROWSER_TESTS') == '1', 'opt-in real Chromium harness')
class RecoveryBrowser(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from playwright.async_api import async_playwright
        self.loop = asyncio.get_running_loop()
        self.previous_handler = self.loop.get_exception_handler()
        self.unhandled = []
        self.loop.set_exception_handler(lambda loop, context: self.unhandled.append(context.get('message', 'unhandled')))
        self.driver = await async_playwright().start()
        self.browser = await self.driver.chromium.launch(executable_path=os.environ.get(
            'PSEG_CHROMIUM', str(Path.home() / 'Library/Caches/ms-playwright/chromium-1181/chrome-mac/Chromium.app/Contents/MacOS/Chromium')))
        self.context = await self.browser.new_context()
        self.page = await self.context.new_page()
        self.posts = 0
        self.wire_credentials = 0
        self.factor_requests = 0
        self.paths = []
        self.mode = 'success'
        self.temp = tempfile.TemporaryDirectory()
        self.verified = False
        self.post_started = asyncio.Event()
        self.release_post = asyncio.Event()
        from aiohttp import web
        app = web.Application()
        app.router.add_route('*', '/{tail:.*}', self.serve)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        self.base = 'http://127.0.0.1:' + str(site._server.sockets[0].getsockname()[1])
        async def guard(route):
            if route.request.url.startswith(self.base + '/'):
                await route.continue_()
            else:
                self.factor_requests += 1
                await route.abort()
        await self.context.route('**/*', guard)

    async def asyncTearDown(self):
        self.release_post.set()
        await self.context.close()
        await self.browser.close()
        await self.driver.stop()
        await self.runner.cleanup()
        self.temp.cleanup()
        await asyncio.sleep(0.05)
        self.loop.set_exception_handler(self.previous_handler)
        self.assertFalse(self.unhandled, 'Unhandled browser callback exception')

    async def serve(self, request):
        from aiohttp import web
        u = types.SimpleNamespace(path=request.path)
        if request.method == 'POST' and 'fixture-password' in await request.text():
            self.wire_credentials += 1
        self.paths.append(u.path)
        if 'factor' in u.path: self.factor_requests += 1
        if request.method == 'POST' and u.path == '/credential':
            self.posts += 1
            self.post_started.set()
            if self.mode == 'post_auth_error':
                return web.Response(status=302, headers={'location': self.base + '/identity'})
            if self.mode == 'cancel': await self.release_post.wait()
            if self.mode == 'redirect_post':
                return web.Response(status=307, headers={'location': self.base + '/credential'})
            if self.mode == 'redirect_untrusted':
                return web.Response(status=307, headers={'location': self.base + '/unknown'})
            if self.mode == 'lost_headers':
                request.transport.close()
                return web.Response()
            if self.mode == 'interrupted':
                response = web.StreamResponse(status=200, headers={'Content-Length': '1000'})
                await response.prepare(request)
                await response.write(b'<html>')
                request.transport.close()
                return response
            return web.Response(status=302, headers={'location': self.base + '/account'})
        if u.path == '/Dashboard/Chart':
            return web.json_response({})
        if u.path == '/Dashboard/ChartData':
            if self.mode == 'protected_failure': return web.json_response({})
            data = {'Data': {'series': [{'name': 'Meter #123 - Off-Peak', 'type': 'column',
                    'data': [{'x': 1738670400000, 'y': 2}]}]}}
            if self.mode == 'flat':
                from test_flat_series import fixture
                data = {'Data': {'series': fixture()}}
            self.last_chart = data
            response = web.json_response(data)
            response.set_cookie('MM_SID', 'fixture-rotated')
            return response
        if u.path == '/bootstrap':
            html = '<script>setTimeout(() => location.replace("/identity"), 80)</script><div role="alert">loading</div>'
        elif u.path == '/identity':
            if self.mode == 'challenge':
                html = '<input autocomplete="one-time-code">'
            else:
                html = '<form method="post" action="/credential"><input name="username"><input name="password" type="password"><button>LOG IN</button></form>'
            if self.mode.startswith('pseg_current_form'):
                html = ('<form method="post" action="/credential">'
                        '<input name="identifier" autocomplete="username">'
                        '<input name="credentials.passcode" type="password" autocomplete="current-password">'
                        '<button>LOG IN</button></form>')
                if self.mode.endswith('_otp'):
                    html += '<input autocomplete="one-time-code">'
            markers = {
                'otp': '<input autocomplete="one-time-code">',
                'factor': '<div data-se="authenticator-verification">factor</div>',
                'captcha': '<iframe title="challenge" src="/bframe"></iframe>',
                'auth_error': '<div class="o-form-error-container">error</div>',
                'generic_info': '<div role="alert">Welcome information</div>',
                'unknown_alert': '<div role="alert">unrecognized</div>',
                'unknown_invalid': '<input aria-invalid="true">',
                'contents_factor': '<div style="display:contents" data-se="authenticator-verification"><span>factor</span></div>',
                'contents_alert': '<div style="display:contents" role="alert">notice</div>',
                'zero_height_factor': '<div style="height:0;width:100px;overflow:hidden" data-se="authenticator-verification"></div>',
                'closed_details_factor': '<details><summary>closed</summary><div data-se="authenticator-verification">factor</div></details>',
                'info_challenge': '<div role="alert">Welcome information</div><input autocomplete="one-time-code">',
                'hidden_passive': '<input hidden autocomplete="one-time-code"><iframe hidden src="/bframe"></iframe><a href="/anchor">captcha</a>',
            }
            html += markers.get(self.mode, '')
            if self.mode == 'post_auth_error' and self.posts:
                html += '<div class="o-form-error-container">error</div>'
            if self.mode == 'ambiguous_user': html += '<input name="username">'
            if self.mode == 'ambiguous': html += '<button>LOG IN</button>'
            if self.mode == 'unsupported': html = html.replace('method="post"', 'method="post" enctype="text/plain"')
            if self.mode == 'untrusted': html = '<script>location.replace("/unknown")</script>'
        elif u.path == '/account':
            html = '<h1>Account</h1>'
        elif u.path in ('/energy', '/Dashboard'):
            html = '<input name="__RequestVerificationToken" value="fixture">'
        else:
            html = '<h1>unknown</h1><input name="username"><input name="password" type="password"><button>LOG IN</button>'
        return web.Response(content_type='text/html', text=html)

    def adapter(self):
        import auto_login
        browser = auto_login.PSEGAutoLogin('fixture-user', 'fixture-password')
        browser.page = self.page
        browser.context = self.context
        browser.login_page_url = self.base + '/bootstrap'
        browser.mysmartenergy_redirect = self.base + '/energy'
        browser.final_dashboard = self.base + '/energy'
        browser.state_path = Path(self.temp.name) / 'sessions/state.json'
        browser.is_account_dashboard = lambda url: url == self.base + '/account'
        actual = browser.wait_for_verified_dashboard
        async def verify(**kwargs):
            self.verified = await actual(timeout=0.4)
            return self.verified
        browser.wait_for_verified_dashboard = verify
        self.client = browser
        return browser

    async def execute(self):
        # Endpoint trust predicates are replaced only with loopback equivalents;
        # the production controller and actual browser locator operations run.
        import auto_login, direct_verify
        from urllib.parse import urlparse
        def capture_location(url):
            if url == self.base + '/energy':
                return urlparse('https://mysmartenergy.psegliny.com/Dashboard')
            return urlparse(url)
        with patch.object(primary, 'identity_page', lambda url: url in (self.base + '/identity', self.base + '/credential')), patch.object(primary, 'account_bootstrap_page', lambda url: url == self.base + '/bootstrap'), patch.object(direct_verify, 'ORIGIN', self.base), patch.object(direct_verify, 'trusted', lambda url, path: url.split('?')[0] == self.base + path), patch.object(auto_login, 'urlparse', capture_location):
            browser = self.adapter()
            result = await primary.primary_attempt(browser, timeout=3)
            self.outcome = {**browser.recovery_diagnostics, "fixture_path": self.page.url, "fixture_requests": self.paths}
            return result

    async def test_normal_bootstrap_does_not_inspect_transient_alert(self):
        self.assertTrue(await self.execute(), getattr(self, "outcome", {}))
        self.assertTrue(self.verified)
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.factor_requests, 0)
        self.assertEqual(self.client.format_cookies_for_api(), 'MM_SID=fixture-rotated')
        saved = json.loads(self.client.state_path.read_text())
        self.assertTrue(any(c['name'] == 'MM_SID' and c['value'] == 'fixture-rotated' for c in saved['cookies']))
        restored = await self.browser.new_context(storage_state=saved)
        self.assertTrue(any(c['value'] == 'fixture-rotated' for c in await restored.cookies()))
        await restored.close()

    async def test_pseg_current_password_form_submits_once(self):
        self.mode = 'pseg_current_form'
        self.assertTrue(await self.execute())
        self.assertEqual(self.posts, 1)

    async def test_pseg_current_password_form_with_distinct_otp_stops(self):
        self.mode = 'pseg_current_form_otp'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 0)

    async def test_visible_challenge_stops_without_submission(self):
        self.mode = 'challenge'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 0)
        self.assertEqual(self.factor_requests, 0)

    async def test_interrupted_submission_never_retried(self):
        self.mode = 'interrupted'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 1)

    async def test_browser_replay_after_lost_headers_is_blocked_before_wire(self):
        self.mode = 'lost_headers'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 1)

    async def test_protected_failure_never_success(self):
        self.mode = 'protected_failure'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 1)

    async def test_ambiguous_controls_and_unknown_location_never_submit(self):
        for mode in ('ambiguous', 'untrusted'):
            self.mode = mode
            self.assertFalse(await self.execute())
            self.assertEqual(self.posts, 0)
            self.assertEqual(self.factor_requests, 0)

    async def test_real_document_replacement_reacquires_only_read(self):
        from recovery_transaction import RecoveryTransaction
        await self.page.goto(self.base + '/identity')
        transaction = RecoveryTransaction({}, asyncio.get_running_loop().time() + 3)
        reads = 0
        async def read():
            nonlocal reads
            reads += 1
            if reads == 1:
                return await self.page.evaluate('() => {window.fixtureReadStarted=true; return new Promise(() => {})}')
            return await primary.human_action(self.page)
        pending = asyncio.create_task(transaction.observe(self.page, read, lambda url: url.startswith(self.base + '/')))
        await self.page.wait_for_function('window.fixtureReadStarted === true')
        await self.page.goto(self.base + '/account')
        self.assertIsNone((await pending).stop_stage)
        self.assertEqual(reads, 2)
        self.assertEqual(self.posts, 0)

    async def test_cancelled_submission_retains_durable_block_across_restart(self):
        from recovery import RecoveryGate
        gate = RecoveryGate('fixture-user', Path(self.temp.name) / 'gate')
        self.assertTrue(gate.reserve())
        self.mode = 'cancel'
        task = asyncio.create_task(self.execute())
        await asyncio.wait_for(self.post_started.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(self.posts, 1)
        self.assertFalse(RecoveryGate('fixture-user', Path(self.temp.name) / 'gate').reserve())

    async def test_flat_and_tou_protected_handoff_use_actual_parser(self):
        import requests
        from test_chart_series import PSEGLIClient
        from chart_client.statistics import directional_points
        from urllib.parse import urlparse
        for mode in ('success', 'flat'):
            self.mode = mode
            self.assertTrue(await self.execute(), self.outcome if hasattr(self, 'outcome') else {})
            cookie = self.client.format_cookies_for_api()
            client = PSEGLIClient(cookie)
            original = client.session.request
            def local_request(method, url, **kwargs):
                kwargs.pop('allow_redirects', None)
                response = original(method, self.base + urlparse(url).path, allow_redirects=False, **kwargs)
                # Adapter preserves the public endpoint identity checked by the
                # real client; all actual sockets remain localhost only.
                response.url = url
                return response
            client.session.request = local_request
            try:
                parsed = await asyncio.to_thread(client._get_usage_data_sync)
                grouped = directional_points(parsed['chart_data'])
                self.assertEqual(set(grouped), {'psegli:flat_usage', 'psegli:flat_export'} if mode == 'flat' else {'psegli:off_peak_usage'})
            finally:
                client.session.close()
        self.assertEqual(self.posts, 2)
        self.assertEqual(self.factor_requests, 0)

    async def test_replacement_during_bound_fill_never_writes_new_document(self):
        from playwright.async_api import ElementHandle
        original = ElementHandle.fill
        triggered = False
        async def replace_then_fill(handle, value, **kwargs):
            nonlocal triggered
            if not triggered:
                triggered = True
                await self.page.goto(self.base + '/unknown')
            return await original(handle, value, **kwargs)
        with patch.object(ElementHandle, 'fill', replace_then_fill):
            with self.assertRaises(Exception): await self.execute()
        self.assertTrue(triggered)
        self.assertEqual(self.posts, 0)
        self.assertEqual(await self.page.locator('input[name=username]').input_value(), '')
        self.assertEqual(await self.page.locator('input[name=password]').input_value(), '')

    async def test_replacement_during_bound_click_never_submits_new_document(self):
        from playwright.async_api import ElementHandle
        original = ElementHandle.click
        async def replace_then_click(handle, **kwargs):
            await self.page.goto(self.base + '/unknown')
            return await original(handle, **kwargs)
        with patch.object(ElementHandle, 'click', replace_then_click):
            with self.assertRaises(Exception): await self.execute()
        self.assertEqual(self.posts, 0)
        self.assertEqual(self.factor_requests, 0)

    async def test_307_cannot_replay_credentials_through_fetch_or_browser(self):
        self.mode = 'redirect_post'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 1)

    async def test_unsupported_credential_encoding_fails_before_wire(self):
        self.mode = 'unsupported'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 0)

    async def test_307_cannot_forward_password_to_untrusted_document(self):
        self.mode = 'redirect_untrusted'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.wire_credentials, 1)

    async def test_typed_stops_zero_credentials_and_zero_factor_actions(self):
        for mode, category, stage in [
            ('otp', 'otp', 'human_action_required'),
            ('factor', 'factor', 'human_action_required'),
            ('captcha', 'captcha', 'human_action_required'),
            ('auth_error', 'auth_error', 'authentication_error'),
            ('generic_info', 'generic_alert', 'document_unclassified'),
            ('unknown_alert', 'generic_alert', 'document_unclassified'),
            ('info_challenge', 'otp', 'human_action_required'),
            ('unknown_invalid', 'unknown', 'document_unclassified'),
            ('contents_factor', 'factor', 'human_action_required'),
            ('contents_alert', 'generic_alert', 'document_unclassified'),
        ]:
            with self.subTest(mode=mode):
                self.mode = mode
                self.assertFalse(await self.execute())
                self.assertEqual(self.outcome['matched_category'], category)
                self.assertEqual(self.outcome['document_class'], 'identity')
                self.assertEqual(self.outcome['stage'], stage)
                self.assertEqual(self.outcome['credential_clicks'], 0)
                self.assertEqual(self.posts, 0)
                self.assertEqual(self.factor_requests, 0)

    async def test_hidden_templates_and_passive_anchor_do_not_fake_challenge(self):
        self.mode = 'hidden_passive'
        self.assertTrue(await self.execute())
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.factor_requests, 0)

    async def test_postcredential_authentication_error_never_resubmits(self):
        self.mode = 'post_auth_error'
        self.assertFalse(await self.execute())
        self.assertEqual(self.outcome['matched_category'], 'auth_error')
        self.assertEqual(self.outcome['stage'], 'authentication_error')
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.outcome['credential_clicks'], 1)
        self.assertEqual(self.factor_requests, 0)

    async def test_duplicate_username_is_not_ready_for_credentials(self):
        self.mode = 'ambiguous_user'
        self.assertFalse(await self.execute())
        self.assertEqual(self.posts, 0)

    async def test_playwright_visibility_parity_zero_size_and_closed_details(self):
        for mode in ('zero_height_factor', 'closed_details_factor'):
            with self.subTest(mode=mode):
                self.mode = mode
                await self.page.goto(self.base + '/identity')
                self.assertFalse(await self.page.locator('[data-se=authenticator-verification]').is_visible())
                self.assertTrue(await self.execute())
        self.assertEqual(self.posts, 2)
        self.assertEqual(self.factor_requests, 0)
