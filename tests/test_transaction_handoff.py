"""HA owns candidate validation and import; browser success is not enough."""
import unittest
from unittest.mock import AsyncMock
import test_session_concurrency as concurrency


class Candidate(str):
    receipt = {'operation_id': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'}


class TransactionHandoff(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = concurrency.SessionConcurrency.asyncSetUp
    asyncTearDown = concurrency.SessionConcurrency.asyncTearDown

    async def test_new_candidate_validates_own_chart_before_commit_and_import(self):
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        with self.assertLogs(self.module._LOGGER, level='INFO') as logs:
            await self.hass.tick(None)
        self.assertEqual(self.client._get_usage_data_sync.call_count, 2)
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=candidate')
        self.assertTrue(any('phase=ha_accepted' in line for line in logs.output))
        self.assertTrue(any('phase=import_committed' in line for line in logs.output))
        self.module.recover_session.assert_not_awaited()

    async def test_parser_failure_never_attempts_credentials_or_overwrites_session(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        self.client._get_usage_data_sync.side_effect = ValueError('fixture-sensitive-data')
        await self.hass.tick(None)
        self.module.recover_session.assert_not_awaited()
        self.module.async_import_usage.assert_not_awaited()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')

    async def test_transport_failure_is_not_auth_rejection_or_credential_permission(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), ConnectionError('fixture')]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        await self.hass.tick(None)
        self.module.recover_session.assert_not_awaited()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')

    async def test_import_error_does_not_repeat_successful_authentication(self):
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        self.module.async_import_usage.side_effect = ValueError('fixture-data-failure')
        with self.assertLogs(self.module._LOGGER, level='INFO') as logs:
            await self.hass.tick(None)
        self.assertFalse(any('phase=import_committed' in line for line in logs.output))
        self.module.recover_session.assert_not_awaited()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=candidate')

    async def test_deferred_import_is_not_reported_committed(self):
        self.hass.is_running = False
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        with self.assertLogs(self.module._LOGGER, level='INFO') as logs:
            await self.hass.tick(None)
        self.assertFalse(any('phase=import_committed' in line for line in logs.output))
        self.module.async_import_usage.assert_not_awaited()

    async def test_chart_json_auth_label_does_not_grant_credential_retry(self):
        self.entry.options = {'allow_credential_recovery': True}
        self.client._test_connection_sync.side_effect = [self.module.InvalidAuth(), True]
        self.module.resume_saved_session.return_value = Candidate('MM_SID=candidate')
        self.client._get_usage_data_sync.side_effect = self.module.InvalidAuth('chart-ambiguous')
        await self.hass.tick(None)
        self.module.recover_session.assert_not_awaited()
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')
