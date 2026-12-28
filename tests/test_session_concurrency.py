"""Full integration callbacks with deterministic offline executor interleavings."""
import asyncio
import importlib.util
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from test_cookie_paths import apply, header


class Entry:
    entry_id = 'entry'

    def __init__(self):
        self.data = {'username': 'fake', 'password': 'fake', 'cookie': 'MM_SID=seed'}
        self.runtime_data = None
        self.unload_callbacks = []

    def async_on_unload(self, callback):
        self.unload_callbacks.append(callback)

    def add_update_listener(self, listener):
        self.listener = listener
        return lambda: None


class Coordinator:
    def __init__(self, hass, *args, **kwargs):
        self.hass = hass

    async def async_shutdown(self):
        pass


def load_integration():
    names = ['homeassistant', 'homeassistant.config_entries', 'homeassistant.const',
             'homeassistant.core', 'homeassistant.exceptions', 'homeassistant.helpers',
             'homeassistant.helpers.update_coordinator', 'homeassistant.helpers.event']
    modules = {name: types.ModuleType(name) for name in names}
    modules['homeassistant.config_entries'].ConfigEntry = Entry
    modules['homeassistant.const'].Platform = object
    modules['homeassistant.core'].HomeAssistant = object
    modules['homeassistant.core'].callback = lambda fn: fn
    modules['homeassistant.exceptions'].ConfigEntryAuthFailed = Exception
    modules['homeassistant.exceptions'].HomeAssistantError = Exception
    modules['homeassistant.helpers.update_coordinator'].DataUpdateCoordinator = Coordinator
    modules['homeassistant.helpers.update_coordinator'].UpdateFailed = Exception
    def track(hass, callback, **kwargs):
        hass.tick = callback
        return lambda: None
    modules['homeassistant.helpers.event'].async_track_time_change = track
    name = '_session_concurrency'
    login = types.ModuleType(name + '.auto_login')
    for attr in ['get_fresh_cookies', 'complete_mfa_login', 'check_addon_health', 'resume_saved_session', 'recover_session']:
        setattr(login, attr, AsyncMock(return_value=None))
    login.MFA_REQUIRED = 'MFA_REQUIRED'
    modules[login.__name__] = login
    source = Path(__file__).parents[1] / 'custom_components/psegli/__init__.py'
    spec = importlib.util.spec_from_file_location(name, source, submodule_search_locations=[str(source.parent)])
    module = importlib.util.module_from_spec(spec)
    modules[name] = module
    return module, spec, modules


class SessionConcurrency(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.module, spec, modules = load_integration()
        self.modules_patch = patch.dict(sys.modules, modules)
        self.modules_patch.start()
        self.addCleanup(self.modules_patch.stop)
        spec.loader.exec_module(self.module)
        self.entry = Entry()
        self.handlers = {}
        self.snapshots = []
        def update(entry, *, data):
            self.snapshots.append(data)
            entry.data = data
        self.hass = types.SimpleNamespace(
            data={}, is_running=True, async_create_task=asyncio.create_task,
            services=types.SimpleNamespace(
                async_register=lambda domain, name, handler, **kw: self.handlers.__setitem__(name, handler),
                async_remove=lambda domain, name: self.handlers.pop(name, None),
                async_call=AsyncMock()),
            config_entries=types.SimpleNamespace(async_update_entry=update))
        self.module.validate_window = lambda *a: None
        self.module.directional_points = lambda *a, **kw: True
        self.module.async_import_usage = AsyncMock(return_value={'fake': 1})
        with patch.object(self.module.PSEGLIClient, '_test_connection_sync', return_value=True):
            self.assertTrue(await self.module.async_setup_entry(self.hass, self.entry))
        self.client = self.hass.data['psegli']['entry']
        self.client._test_connection_sync = MagicMock(return_value=True)
        self.client._get_usage_data_sync = MagicMock(return_value={'chart_data': {}})
        self.addCleanup(self.client.session.close)
        self.tasks = []
        self.releases = []

    async def asyncTearDown(self):
        for release in self.releases:
            release.set()
        for task in self.tasks:
            if not task.done():
                task.cancel()
        if self.tasks:
            await asyncio.wait_for(asyncio.gather(*self.tasks, return_exceptions=True), 5)

    def task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    async def start_import(self):
        started = asyncio.Event()
        release = threading.Event()
        self.releases.append(release)
        loop = asyncio.get_running_loop()
        def fetch(*args):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise AssertionError('test failed to release offline request')
            # Simulate a response arriving late, on the real requests cookie jar.
            apply(self.client, '/Dashboard/Chart', 'MM_SID=late; Path=/; Secure')
            return {'chart_data': {}}
        self.client._get_usage_data_sync = MagicMock(side_effect=fetch)
        task = self.task(self.handlers['update_statistics'](types.SimpleNamespace(data={})))
        await asyncio.wait_for(started.wait(), 2)
        return task, release

    async def queued(self, coroutine):
        attempted = asyncio.Event()
        async def run():
            attempted.set()
            return await coroutine
        task = self.task(run())
        await attempted.wait()  # The task then runs to its lock acquisition.
        return task

    async def test_options_during_startup_validation_are_reconciled_before_setup_completes(self):
        for invalid in [False, True]:
            with self.subTest(invalid=invalid):
                entry = Entry()
                self.hass.data = {}
                started = asyncio.Event()
                release = threading.Event()
                self.releases.append(release)
                loop = asyncio.get_running_loop()
                def startup_check():
                    loop.call_soon_threadsafe(started.set)
                    if not release.wait(5):
                        raise AssertionError('unreleased startup validation')
                    client = self.hass.data['psegli']['entry']
                    apply(client, '/Dashboard', 'MM_SID=stale-startup; Path=/; Secure')
                    if invalid:
                        raise self.module.InvalidAuth()
                    return True
                with patch.object(self.module.PSEGLIClient, '_test_connection_sync', side_effect=startup_check) as check:
                    setup = self.task(self.module.async_setup_entry(self.hass, entry))
                    await asyncio.wait_for(started.wait(), 2)
                    self.assertFalse(hasattr(entry, 'listener'))
                    entry.data = {**entry.data, 'cookie': 'MM_SID=new-options'}
                    release.set()
                    self.assertTrue(await asyncio.wait_for(setup, 3))
                    check.assert_called_once()  # No additional validation/login.
                client = self.hass.data['psegli']['entry']
                self.addCleanup(client.session.close)
                self.assertEqual(client.cookie, 'MM_SID=new-options')
                self.assertIn('MM_SID=new-options', header(client))
                self.assertNotIn('stale-startup', header(client))
                self.assertEqual(entry.data['session_cookie_source'], client.cookie)
                self.assertEqual(entry.data['session_cookies'], client.export_session())
                self.assertIs(entry.runtime_data.client, client)

    async def test_scheduled_check_waits_for_import_and_persists_latest_response(self):
        importing, release = await self.start_import()
        with patch.object(self.client, 'test_connection', wraps=self.client.test_connection) as check:
            scheduled = await self.queued(self.hass.tick(None))
            check.assert_not_awaited()
            self.client._test_connection_sync.assert_not_called()
            self.assertFalse(scheduled.done())
            release.set()
            await asyncio.wait_for(asyncio.gather(importing, scheduled), 3)
            check.assert_awaited_once()
        self.client._test_connection_sync.assert_called_once()
        self.assertIn('MM_SID=late', header(self.client))
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())
        self.assertEqual(self.module.async_import_usage.await_count, 2)

    async def test_manual_refresh_waits_and_reuses_client_without_double_reset(self):
        importing, release = await self.start_import()
        self.module.check_addon_health.return_value = True
        self.module.get_fresh_cookies.return_value = 'MM_SID=fresh'
        self.hass.is_running = False  # Skip the existing follow-up recorder import.
        with patch.object(self.client, 'update_cookie', wraps=self.client.update_cookie) as update:
            refreshing = await self.queued(self.handlers['refresh_cookie'](types.SimpleNamespace(data={})))
            self.module.get_fresh_cookies.assert_not_awaited()
            update.assert_not_called()
            release.set()
            await asyncio.wait_for(asyncio.gather(importing, refreshing), 3)
            update.assert_called_once_with('MM_SID=fresh')
        self.assertIs(self.entry.runtime_data.client, self.client)
        self.assertIn('MM_SID=fresh', header(self.client))
        self.assertNotIn('late', header(self.client))
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())

    async def test_refresh_followup_import_reenters_transaction_and_keeps_validation_rotation(self):
        self.module.check_addon_health.return_value = True
        self.module.get_fresh_cookies.return_value = 'MM_SID=fresh'
        def check():
            apply(self.client, '/Dashboard', 'MM_SID=validated; Path=/; Secure')
            return True
        self.client._test_connection_sync.side_effect = check
        await asyncio.wait_for(self.handlers['refresh_cookie'](types.SimpleNamespace(data={})), 3)
        self.assertEqual(self.module.async_import_usage.await_count, 1)
        self.assertIn('MM_SID=validated', header(self.client))
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())
        self.assertIs(self.entry.runtime_data.client, self.client)

    async def test_mfa_completion_waits_for_import_and_reuses_client(self):
        importing, release = await self.start_import()
        self.module.check_addon_health.return_value = True
        self.module.complete_mfa_login.return_value = 'MM_SID=verified'
        self.hass.is_running = False
        with patch.object(self.client, 'update_cookie', wraps=self.client.update_cookie) as update:
            completing = await self.queued(self.handlers['enter_mfa_code'](
                types.SimpleNamespace(data={'code': 'not-real'})))
            self.module.complete_mfa_login.assert_not_awaited()
            update.assert_not_called()
            release.set()
            await asyncio.wait_for(asyncio.gather(importing, completing), 3)
            update.assert_called_once_with('MM_SID=verified')
        self.assertIn('MM_SID=verified', header(self.client))
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())

    async def test_late_manual_browser_results_do_not_overwrite_options(self):
        for service, browser_call, data in [
                ('refresh_cookie', 'get_fresh_cookies', {}),
                ('enter_mfa_code', 'complete_mfa_login', {'code': 'not-real'})]:
            with self.subTest(service=service):
                self.module.check_addon_health.return_value = True
                started, release = asyncio.Event(), asyncio.Event()
                async def browser_result(*args, **kwargs):
                    started.set()
                    await release.wait()
                    return 'MM_SID=stale-browser'
                getattr(self.module, browser_call).side_effect = browser_result
                pending = self.task(self.handlers[service](types.SimpleNamespace(data=data)))
                await asyncio.wait_for(started.wait(), 2)
                self.entry.data = {**self.entry.data, 'cookie': 'MM_SID=' + service}
                options = await self.queued(self.module.async_update_options(self.hass, self.entry))
                release.set()
                await asyncio.wait_for(asyncio.gather(pending, options), 3)
                self.assertIn('MM_SID=' + service, header(self.client))
                self.assertNotIn('stale-browser', str(self.entry.data))

    async def test_connection_executor_exception_is_not_retried(self):
        self.client._test_connection_sync.side_effect = RuntimeError('offline failure')
        with self.assertRaises(RuntimeError):
            await self.client.test_connection()
        self.client._test_connection_sync.assert_called_once()

    async def test_cancelled_import_drains_executor_before_options_and_drops_stale_persistence(self):
        importing, release = await self.start_import()
        self.entry.data = {**self.entry.data, 'cookie': 'MM_SID=options'}
        before = len(self.snapshots)
        importing.cancel()
        options = await self.queued(self.module.async_update_options(self.hass, self.entry))
        importing.cancel()  # Repeated cancellation still cannot release ownership early.
        await asyncio.sleep(0)
        self.assertFalse(importing.done())
        self.assertFalse(options.done())
        self.assertEqual(self.client.cookie, 'MM_SID=seed')
        release.set()
        results = await asyncio.wait_for(asyncio.gather(importing, options, return_exceptions=True), 3)
        self.assertIsInstance(results[0], asyncio.CancelledError)
        self.assertEqual(len(self.snapshots), before + 1)
        self.assertIn('MM_SID=options', header(self.client))
        self.assertNotIn('late', header(self.client))
        self.assertEqual(self.entry.data['session_cookie_source'], 'MM_SID=options')
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())

    async def test_options_during_initial_check_skip_stale_renewal_and_import(self):
        for invalid in [False, True]:
            with self.subTest(invalid=invalid):
                # Each interleaving starts with a matching client/config source.
                self.module.resume_saved_session.reset_mock()
                self.module.async_import_usage.reset_mock()
                started = asyncio.Event()
                release = threading.Event()
                self.releases.append(release)
                loop = asyncio.get_running_loop()
                def check():
                    loop.call_soon_threadsafe(started.set)
                    if not release.wait(5):
                        raise AssertionError('unreleased offline check')
                    if invalid:
                        raise self.module.InvalidAuth()
                    return True
                self.client._test_connection_sync.side_effect = check
                scheduled = self.task(self.hass.tick(None))
                await asyncio.wait_for(started.wait(), 2)
                cookie = 'MM_SID=options-' + str(invalid)
                self.entry.data = {**self.entry.data, 'cookie': cookie}
                options = await self.queued(self.module.async_update_options(self.hass, self.entry))
                release.set()
                await asyncio.wait_for(asyncio.gather(scheduled, options), 3)
                self.module.resume_saved_session.assert_not_awaited()
                self.module.async_import_usage.assert_not_awaited()
                self.assertIn(cookie, header(self.client))
                self.assertEqual(self.entry.data['session_cookie_source'], cookie)

    async def test_late_browser_renewal_cannot_overwrite_options(self):
        self.client._test_connection_sync.side_effect = self.module.InvalidAuth()
        started, release = asyncio.Event(), asyncio.Event()
        async def resume(*args):
            started.set()
            await release.wait()
            return 'MM_SID=stale-browser'
        self.module.resume_saved_session.side_effect = resume
        scheduled = self.task(self.hass.tick(None))
        await asyncio.wait_for(started.wait(), 2)
        self.entry.data = {**self.entry.data, 'cookie': 'MM_SID=options'}
        options = await self.queued(self.module.async_update_options(self.hass, self.entry))
        release.set()
        await asyncio.wait_for(asyncio.gather(scheduled, options), 3)
        self.assertIn('MM_SID=options', header(self.client))
        self.assertEqual(self.entry.data['cookie'], 'MM_SID=options')
        self.assertNotIn('stale-browser', str(self.entry.data))

    async def test_rejected_renewal_preserves_scoped_state_and_next_tick_can_recover(self):
        for failure in [self.module.InvalidAuth, ConnectionError]:
            with self.subTest(failure=failure):
                self.client.update_cookie('MM_SID=seed')
                apply(self.client, '/Dashboard/Chart', 'SCOPED=original; Path=/Dashboard; Secure')
                self.module.resume_saved_session.reset_mock()
                self.module.resume_saved_session.side_effect = ['MM_SID=rejected', 'MM_SID=accepted']
                initial = {}
                count = 0
                def check():
                    nonlocal count
                    count += 1
                    if count == 1:
                        # Retain a deletion from the original failed session;
                        # rollback must not reconstruct/resurrect its root seed.
                        apply(self.client, '/Dashboard', 'MM_SID=; Path=/; Max-Age=0')
                        initial['state'] = self.client.export_session()
                        initial['names'] = self.client._bootstrap_names.copy()
                        raise self.module.InvalidAuth()
                    if count == 2:
                        apply(self.client, '/Dashboard', 'MM_SID=rejected-rotation; Path=/; Secure')
                        raise failure()
                    if count == 3:
                        raise self.module.InvalidAuth()
                    return True
                self.client._test_connection_sync.side_effect = check
                await self.hass.tick(None)
                self.assertEqual(self.client.cookie, 'MM_SID=seed')
                self.assertEqual(self.entry.data['cookie'], 'MM_SID=seed')
                self.assertEqual(self.client.export_session(), initial['state'])
                self.assertEqual(self.client._bootstrap_names, initial['names'])
                self.assertEqual(self.entry.data['session_cookies'], initial['state'])
                self.assertNotIn('MM_SID=', header(self.client))
                await self.hass.tick(None)
                self.assertEqual(count, 4)
                self.assertEqual(self.module.resume_saved_session.await_count, 2)
                self.assertEqual(self.client.cookie, 'MM_SID=accepted')
                self.assertEqual(self.entry.data['cookie'], self.client.cookie)
                self.assertIn('MM_SID=accepted', header(self.client))
                self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())
                # Prepare the next independent subcase's config source.
                self.entry.data = {**self.entry.data, 'cookie': 'MM_SID=seed'}

    async def test_cancelled_candidate_drains_rolls_back_and_next_tick_checks(self):
        previous_state = self.client.export_session()
        previous_names = self.client._bootstrap_names.copy()
        started = asyncio.Event()
        release = threading.Event()
        self.releases.append(release)
        loop = asyncio.get_running_loop()
        count = 0
        def check():
            nonlocal count
            count += 1
            if count == 1:
                raise self.module.InvalidAuth()
            if count == 2:
                loop.call_soon_threadsafe(started.set)
                if not release.wait(5):
                    raise AssertionError('unreleased candidate validation')
                apply(self.client, '/Dashboard', 'MM_SID=cancelled-candidate; Path=/; Secure')
            return True
        self.client._test_connection_sync.side_effect = check
        self.module.resume_saved_session.return_value = 'MM_SID=candidate'
        scheduled = self.task(self.hass.tick(None))
        await asyncio.wait_for(started.wait(), 2)
        scheduled.cancel()
        await asyncio.sleep(0)
        self.assertFalse(scheduled.done())
        release.set()
        await asyncio.wait_for(asyncio.gather(scheduled, return_exceptions=True), 3)
        self.assertTrue(scheduled.cancelled())
        self.assertEqual(self.client.cookie, self.entry.data['cookie'])
        self.assertEqual(self.client.export_session(), previous_state)
        self.assertEqual(self.client._bootstrap_names, previous_names)
        self.assertEqual(self.entry.data['session_cookies'], previous_state)
        await self.hass.tick(None)
        self.assertEqual(count, 3)
        self.assertEqual(self.module.resume_saved_session.await_count, 1)

    async def test_options_during_candidate_validation_win_without_stale_notice(self):
        for failure in [False, True]:
            with self.subTest(failure=failure):
                self.hass.services.async_call.reset_mock()
                started = asyncio.Event()
                release = threading.Event()
                self.releases.append(release)
                loop = asyncio.get_running_loop()
                count = 0
                def check():
                    nonlocal count
                    count += 1
                    if count == 1:
                        raise self.module.InvalidAuth()
                    loop.call_soon_threadsafe(started.set)
                    if not release.wait(5):
                        raise AssertionError('unreleased candidate validation')
                    apply(self.client, '/Dashboard', 'MM_SID=stale-candidate; Path=/; Secure')
                    if failure:
                        raise ConnectionError()
                    return True
                self.client._test_connection_sync.side_effect = check
                self.module.resume_saved_session.return_value = 'MM_SID=candidate'
                scheduled = self.task(self.hass.tick(None))
                await asyncio.wait_for(started.wait(), 2)
                cookie = 'MM_SID=new-options-' + str(failure)
                self.entry.data = {**self.entry.data, 'cookie': cookie}
                options = await self.queued(self.module.async_update_options(self.hass, self.entry))
                release.set()
                await asyncio.wait_for(asyncio.gather(scheduled, options), 3)
                self.assertEqual(self.client.cookie, cookie)
                self.assertEqual(self.entry.data['cookie'], cookie)
                self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())
                self.assertIn(cookie, header(self.client))
                self.assertNotIn('stale-candidate', str(self.entry.data))
                self.hass.services.async_call.assert_not_awaited()

    async def test_unload_waits_for_active_import_and_ignores_old_service_callback(self):
        importing, release = await self.start_import()
        old_refresh = self.handlers['refresh_cookie']
        unloading = await self.queued(self.module.async_unload_entry(self.hass, self.entry))
        self.assertFalse(unloading.done())
        release.set()
        await asyncio.wait_for(asyncio.gather(importing, unloading), 3)
        self.assertNotIn('entry', self.hass.data['psegli'])
        await old_refresh(types.SimpleNamespace(data={}))
        self.module.check_addon_health.assert_not_awaited()
        self.assertFalse(self.handlers)

    async def test_scheduled_executor_cancellation_during_unload_is_drained(self):
        started = asyncio.Event()
        release = threading.Event()
        self.releases.append(release)
        loop = asyncio.get_running_loop()
        def check():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise AssertionError('unreleased offline check')
            apply(self.client, '/Dashboard', 'MM_SID=checked; Path=/; Secure')
            return True
        self.client._test_connection_sync.side_effect = check
        scheduled = self.task(self.hass.tick(None))
        await asyncio.wait_for(started.wait(), 2)
        unloading = await self.queued(self.module.async_unload_entry(self.hass, self.entry))
        self.assertFalse(unloading.done())
        self.assertFalse(scheduled.done())
        release.set()
        await asyncio.wait_for(unloading, 3)
        self.assertTrue(scheduled.cancelled())
        self.assertEqual(self.entry.data['session_cookies'], self.client.export_session())
        self.assertIn('checked', str(self.entry.data['session_cookies']))
        self.assertNotIn('entry', self.hass.data['psegli'])
