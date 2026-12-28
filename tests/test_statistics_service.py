"""Exercise full service closure for window serialization and stop-on-failure."""
import ast
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import types
import unittest
from unittest.mock import AsyncMock, MagicMock
from test_statistics import pseg, series

class FakeHomeAssistantError(Exception):
    pass

TREE = ast.parse((Path(__file__).parents[1] / 'custom_components/psegli/__init__.py').read_text())
SETUP = next(n for n in TREE.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'async_setup_entry')
SERVICE = next(n for n in SETUP.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'async_update_statistics_manual')


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, fetch):
        client = types.SimpleNamespace(get_usage_data=fetch)
        self.persist = MagicMock()
        self.writer = AsyncMock(return_value={'psegli:off_peak_usage': 1})
        self.hass = types.SimpleNamespace(is_running=True, data={'psegli': {'entry': client}})
        env = dict(client=client, HomeAssistantError=FakeHomeAssistantError, Any=object, hass=self.hass, entry=types.SimpleNamespace(entry_id='entry'),
                   DOMAIN='psegli', _LOGGER=MagicMock(), statistics_lock=asyncio.Lock(),
                   datetime=datetime, timedelta=timedelta, LOCAL_TIME=pseg.LOCAL_TIME,
                   date_windows=pseg.date_windows, directional_points=pseg.directional_points,
                   validate_window=pseg.validate_window, asyncio=asyncio,
                   async_import_usage=self.writer, persist_session=self.persist)
        exec(compile(ast.Module(body=[SERVICE], type_ignores=[]), '<service>', 'exec'), env)
        return env[SERVICE.name]

    async def test_chronological_windows_stop_on_empty_and_persist_session(self):
        async def fetch(start_date, end_date):
            if fetch_mock.await_count == 2:
                return {'chart_data': {}}
            return {'chart_data': {'Meter #1 - Off-Peak': series([1], start=start_date)}}
        fetch_mock = AsyncMock(side_effect=fetch)
        service = self.make_service(fetch_mock)
        with self.assertRaisesRegex(FakeHomeAssistantError, "PSEG statistics update stopped:"):
            await service(types.SimpleNamespace(data={'days_back': 65}))
        self.assertEqual(fetch_mock.await_count, 2)
        self.assertEqual(self.writer.await_count, 1)
        self.persist.assert_called_once()
        first, second = [call.kwargs for call in fetch_mock.call_args_list]
        self.assertEqual(first['end_date'] + timedelta(days=1), second['start_date'])
        self.assertLessEqual((first['end_date'] - first['start_date']).days, 27)

    async def test_concurrent_requests_never_overlap_mutable_chart_context(self):
        active = 0
        async def fetch(start_date, end_date):
            nonlocal active
            active += 1
            self.assertEqual(active, 1)
            await asyncio.sleep(0)
            active -= 1
            return {'chart_data': {'Meter #1 - Off-Peak': series([1], start=start_date)}}
        service = self.make_service(AsyncMock(side_effect=fetch))
        await asyncio.gather(service(types.SimpleNamespace(data={})), service(types.SimpleNamespace(data={})))
        self.assertEqual(self.writer.await_count, 2)

    async def test_startup_defers_without_fetch_or_recorder(self):
        fetch = AsyncMock()
        service = self.make_service(fetch)
        self.hass.is_running = False
        await service(types.SimpleNamespace(data={}))
        fetch.assert_not_called(); self.writer.assert_not_called()

    async def test_parser_failure_is_useful_error_and_never_reaches_recorder(self):
        service=self.make_service(AsyncMock(side_effect=ValueError('Misaligned meter columns')))
        with self.assertRaisesRegex(FakeHomeAssistantError,'PSEG statistics update stopped: Misaligned meter columns'):
            await service(types.SimpleNamespace(data={'days_back':15}))
        self.writer.assert_not_awaited();self.persist.assert_called_once()
