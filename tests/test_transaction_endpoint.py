"""Actual MFA endpoint must return the last finalized snapshot, not prior string."""
import types
import unittest
from unittest.mock import AsyncMock
import test_recovery_evidence as evidence_tests


class EndpointSnapshot(unittest.IsolatedAsyncioTestCase):
    async def test_rotation_or_deletion_after_continuation_never_returns_old_cookie(self):
        for latest in ('MM_SID=after-finalization', ''):
            browser = types.SimpleNamespace(continue_after_mfa=AsyncMock(return_value='MM_SID=before-finalization'),
                                            cleanup=AsyncMock())
            snapshot = {'cookies': 'MM_SID=before-finalization'}
            async def rearm():
                snapshot['cookies'] = latest
            browser.rearm_after_manual = rearm
            browser.format_cookies_for_api = lambda: snapshot['cookies']
            api = evidence_tests.EvidenceBoundary().api(browser)
            api._mfa_session = browser
            result = await api.login_mfa(api.MfaRequest(code='fixture-code'))
            self.assertEqual(result.cookies, latest or None)
            self.assertEqual(result.success, bool(latest))
            self.assertNotEqual(result.cookies, 'MM_SID=before-finalization')
            browser.cleanup.assert_awaited_once()
            self.assertIsNone(api._mfa_session)
