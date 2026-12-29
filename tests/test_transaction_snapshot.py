"""Offline contracts for one protected check and its durable browser snapshot."""
import asyncio
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


# Reuse the inert Playwright loader; no browser/provider/HA access is possible.
spec = importlib.util.spec_from_file_location(
    'snapshot_retention', Path(__file__).with_name('test_session_retention.py'))
retention = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retention)
browser = retention.browser
from recovery import RecoveryGate
from recovery_transaction import RecoveryTransaction


class RotatingContext:
    def __init__(self):
        self.events = []
        self.rotate('before')
        self.cookies = AsyncMock(side_effect=self.read_cookies)
        self.storage_state = AsyncMock(side_effect=self.read_state)

    def rotate(self, generation):
        self.state = {
            'cookies': [
                {'name': 'MM_SID', 'value': 'fixture-' + generation,
                 'domain': 'mysmartenergy.psegliny.com', 'path': '/'},
                {'name': '__RequestVerificationToken', 'value': 'csrf-' + generation,
                 'domain': 'mysmartenergy.psegliny.com', 'path': '/'},
            ],
            'origins': [{'origin': 'https://myaccount.psegliny.com',
                         'localStorage': [{'name': 'fixture-session', 'value': generation}]}],
        }

    async def read_cookies(self, urls):
        self.events.append('cookies')
        return copy.deepcopy(self.state['cookies'])

    async def read_state(self):
        self.events.append('storage')
        return copy.deepcopy(self.state)


class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    def make_browser(self, root, unattended=False):
        client = browser.PSEGAutoLogin('fixture@example.invalid', 'fixture-password')
        client.state_path = Path(root) / 'sessions' / client.state_path.name
        client.unattended = unattended
        client.recovery_diagnostics = {'protected_verified': False, 'storage_persisted': False}
        token = types.SimpleNamespace(count=AsyncMock(return_value=1),
                                      input_value=AsyncMock(return_value='fixture-dom-token'))
        client.page = types.SimpleNamespace(
            url=client.final_dashboard, locator=lambda _: types.SimpleNamespace(first=token))
        client.context = RotatingContext()
        return client

    def verifier(self, client, result=True, error=None):
        async def protected(context):
            self.assertIs(context, client.context)
            context.events.append('protected')
            context.rotate('after')
            if error is not None:
                raise error
            return result
        check = AsyncMock(side_effect=protected)
        return types.SimpleNamespace(DirectVerifier=lambda: types.SimpleNamespace(
            protected=check, protected_reason='protected_unavailable')), check

    def assert_snapshot(self, client):
        expected = copy.deepcopy(client.context.state)
        self.assertEqual(json.loads(client.state_path.read_text()), expected)
        self.assertEqual(client.load_storage_state(), expected)
        self.assertEqual(client.target_cookies, expected['cookies'])
        self.assertEqual(client.format_cookies_for_api(),
                         'MM_SID=fixture-after; __RequestVerificationToken=csrf-after')
        self.assertNotIn('before', client.state_path.read_text())
        self.assertEqual(client.state_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(client.state_path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(client.context.events[0], 'protected')
        self.assertEqual(client.context.events.count('protected'), 1)
        client.context.cookies.assert_awaited_with([client.final_dashboard])

    async def test_finalize_exports_only_post_verification_snapshot_in_both_modes(self):
        for unattended in (False, True):
            with self.subTest(unattended=unattended), tempfile.TemporaryDirectory() as tmp:
                client = self.make_browser(tmp, unattended)
                verifier, check = self.verifier(client)
                with patch.dict(sys.modules, {'direct_verify': verifier}):
                    self.assertTrue(await client.finalize_session())
                check.assert_awaited_once()
                self.assertEqual(client.unattended, unattended)
                self.assertTrue(client.recovery_diagnostics['protected_verified'])
                self.assertTrue(client.recovery_diagnostics['storage_persisted'])
                self.assert_snapshot(client)

    async def test_manual_rearm_uses_same_snapshot_and_persists_before_gate_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self.make_browser(tmp)
            verifier, check = self.verifier(client)
            def rearm():
                self.assert_snapshot(client)
            gate = types.SimpleNamespace(verified=MagicMock(side_effect=rearm))
            with patch.dict(sys.modules, {'direct_verify': verifier,
                    'recovery': types.SimpleNamespace(RecoveryGate=lambda _: gate)}):
                result = await client.rearm_after_manual()
            check.assert_awaited_once()
            gate.verified.assert_called_once()
            self.assertEqual(result['outcome'], 'verified')
            self.assert_snapshot(client)

    async def test_failed_protected_check_neither_persists_nor_rearms(self):
        for manual in (False, True):
            with self.subTest(manual=manual), tempfile.TemporaryDirectory() as tmp:
                client = self.make_browser(tmp)
                verifier, check = self.verifier(client, result=False)
                gate = types.SimpleNamespace(verified=MagicMock())
                with patch.dict(sys.modules, {'direct_verify': verifier,
                        'recovery': types.SimpleNamespace(RecoveryGate=lambda _: gate)}):
                    if manual:
                        self.assertNotEqual((await client.rearm_after_manual())['outcome'], 'verified')
                    else:
                        self.assertFalse(await client.finalize_session())
                check.assert_awaited_once()
                gate.verified.assert_not_called()
                client.context.storage_state.assert_not_awaited()
                self.assertFalse(client.state_path.exists())
                self.assertFalse(client.recovery_diagnostics['storage_persisted'])

    async def test_persistence_failure_cannot_report_success_or_rearm(self):
        for manual in (False, True):
            with self.subTest(manual=manual), tempfile.TemporaryDirectory() as tmp:
                client = self.make_browser(tmp, unattended=True)
                verifier, check = self.verifier(client)
                gate = types.SimpleNamespace(verified=MagicMock())
                with patch.dict(sys.modules, {'direct_verify': verifier,
                        'recovery': types.SimpleNamespace(RecoveryGate=lambda _: gate)}), \
                        patch.object(browser.os, 'replace', side_effect=OSError('fixture write failure')):
                    if manual:
                        self.assertNotEqual((await client.rearm_after_manual())['outcome'], 'verified')
                    else:
                        try:
                            result = await client.finalize_session()
                        except OSError:
                            result = False
                        self.assertFalse(result)
                check.assert_awaited_once()
                gate.verified.assert_not_called()
                self.assertTrue(client.unattended)
                self.assertFalse(client.state_path.exists())
                self.assertEqual(list(client.state_path.parent.glob('.session-*')), [])
                self.assertFalse(client.recovery_diagnostics['storage_persisted'])

    async def test_saved_snapshot_reloads_for_same_account_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self.make_browser(tmp)
            verifier, _ = self.verifier(client)
            with patch.dict(sys.modules, {'direct_verify': verifier}):
                self.assertTrue(await client.finalize_session())
            restored = browser.PSEGAutoLogin(' FIXTURE@example.invalid ', '')
            restored.state_path = client.state_path.parent / restored.state_path.name
            self.assertEqual(restored.load_storage_state(), client.context.state)
            other = browser.PSEGAutoLogin('other@example.invalid', '')
            other.state_path = client.state_path.parent / other.state_path.name
            self.assertNotEqual(other.state_path, restored.state_path)
            self.assertIsNone(other.load_storage_state())

    async def test_manual_cancellation_leaves_durable_reservation_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self.make_browser(tmp)
            gate = RecoveryGate(client.email, Path(tmp) / 'gate')
            self.assertTrue(gate.reserve())
            reserved = gate.path.read_bytes()
            verifier, check = self.verifier(client, error=asyncio.CancelledError())
            with patch.dict(sys.modules, {'direct_verify': verifier,
                    'recovery': types.SimpleNamespace(RecoveryGate=lambda _: gate)}):
                with self.assertRaises(asyncio.CancelledError):
                    await client.rearm_after_manual()
            check.assert_awaited_once()
            self.assertEqual(gate.path.read_bytes(), reserved)
            self.assertFalse(RecoveryGate(client.email, gate.root).reserve())
            client.context.storage_state.assert_not_awaited()
            self.assertFalse(client.state_path.exists())


# Model Playwright's exception identity without importing/launching Playwright.
NavigationError = type('Error', (Exception,), {'__module__': 'playwright._impl._errors'})


class ObservationTests(unittest.IsolatedAsyncioTestCase):
    def transaction(self, expired=False):
        return RecoveryTransaction({}, asyncio.get_running_loop().time() + (-1 if expired else 10))

    def page(self):
        return types.SimpleNamespace(url='https://myaccount.psegliny.com/first',
            is_closed=MagicMock(return_value=False), fill=AsyncMock(), click=AsyncMock(), goto=AsyncMock())

    @staticmethod
    def trusted(url):
        return url in {'https://myaccount.psegliny.com/first',
                       'https://myaccount.psegliny.com/second'}

    def assert_no_actions(self, page):
        for name in ('fill', 'click', 'goto'):
            getattr(page, name).assert_not_awaited()

    async def test_known_actual_document_change_reobserves_read_only(self):
        for message in ('Execution context was destroyed, most likely because of a navigation',
                        'Navigation interrupted by another navigation'):
            with self.subTest(message=message):
                page = self.page()
                async def first_read():
                    page.url = 'https://myaccount.psegliny.com/second'
                    raise NavigationError(message)
                async def read():
                    if reader.await_count == 1:
                        return await first_read()
                    return 'fixture-observation'
                reader = AsyncMock(side_effect=read)
                transaction = self.transaction()
                deadline = transaction.deadline
                self.assertEqual(await transaction.observe(page, reader, self.trusted), 'fixture-observation')
                self.assertEqual(reader.await_count, 2)
                self.assertEqual(transaction.deadline, deadline)
                self.assert_no_actions(page)

    async def test_unknown_unchanged_closed_untrusted_and_expired_errors_propagate(self):
        cases = ('unknown', 'lookalike', 'unchanged', 'closed', 'untrusted', 'expired')
        for case in cases:
            with self.subTest(case=case):
                page = self.page()
                error = (RuntimeError('Execution context was destroyed') if case == 'lookalike'
                         else NavigationError('unrecognized browser error' if case == 'unknown'
                                              else 'Execution context was destroyed'))
                async def failed_read():
                    if case != 'unchanged':
                        page.url = ('https://untrusted.invalid/' if case == 'untrusted'
                                    else 'https://myaccount.psegliny.com/second')
                    if case == 'closed':
                        page.is_closed.return_value = True
                    raise error
                reader = AsyncMock(side_effect=failed_read)
                with self.assertRaises(type(error)) as raised:
                    await self.transaction(expired=case == 'expired').observe(page, reader, self.trusted)
                self.assertIs(raised.exception, error)
                reader.assert_awaited_once()
                self.assert_no_actions(page)

    async def test_initial_untrusted_page_is_not_read(self):
        page = self.page()
        page.url = 'https://untrusted.invalid/'
        read = AsyncMock()
        with self.assertRaises(ValueError):
            await self.transaction().observe(page, read, self.trusted)
        read.assert_not_awaited()
        self.assert_no_actions(page)


if __name__ == '__main__':
    unittest.main()
