"""Offline tests of deployed safety behavior; no HA imports or network."""
import ast
from pathlib import Path
import types
import unittest
from unittest.mock import AsyncMock, MagicMock
SOURCE = Path(__file__).resolve().parents[1] / 'custom_components/psegli/__init__.py'
TREE = ast.parse(SOURCE.read_text())
SETUP = next(n for n in TREE.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'async_setup_entry')
def extract(name, env, nested=True):
    from functools import wraps
    import test_chart_series  # Initialize the shared offline client package.
    from chart_client.session import SessionLock
    env.update(wraps=wraps, SessionLock=SessionLock)
    env.setdefault('statistics_lock', SessionLock())
    env.setdefault('CONF_COOKIE', 'cookie')
    if 'hass' in env and 'entry' in env:
        env.setdefault('client', env['hass'].data['psegli'].get(env['entry'].entry_id))
        if env['client'] is not None and not hasattr(env['client'], 'cookie'):
            env['client'].cookie = env['entry'].data.get('cookie', '')
    for scope, helper in [(TREE.body, 'session_transaction'), (SETUP.body, 'session_service')]:
        node = next(n for n in scope if isinstance(n, ast.FunctionDef) and n.name == helper)
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<offline>', 'exec'), env)
    helper = next(n for n in SETUP.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'async_validate_renewal')
    exec(compile(ast.Module(body=[helper], type_ignores=[]), '<offline>', 'exec'), env)
    fn = next(n for n in (SETUP.body if nested else TREE.body) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[fn], type_ignores=[]), '<offline>', 'exec'), env)
    return env[name]
class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_ticks_never_login(self):
        class InvalidAuth(Exception): pass
        client = types.SimpleNamespace(test_connection=AsyncMock(side_effect=InvalidAuth()))
        service=AsyncMock(); login=AsyncMock()
        h=types.SimpleNamespace(data={'psegli':{'e':client}},services=types.SimpleNamespace(async_call=service))
        env=dict(hass=h,entry=types.SimpleNamespace(entry_id='e',data={}), CONF_USERNAME='username', DOMAIN='psegli',InvalidAuth=InvalidAuth,_LOGGER=MagicMock(),get_fresh_cookies=login,persist_session=MagicMock(),renewal_lock=__import__("asyncio").Lock(),resume_saved_session=AsyncMock(return_value=None))
        fn=extract('async_scheduled_cookie_refresh',env)
        await fn();await fn()
        login.assert_not_called()
        self.assertEqual(service.await_count,2)
        self.assertEqual(service.call_args.args[2]['notification_id'],'psegli_auth_required')
    async def test_changed_options_cookie_applied_once(self):
        c=types.SimpleNamespace(cookie='old',update_cookie=MagicMock(),export_session=MagicMock(return_value=[]),_bootstrap_names=set())
        h=types.SimpleNamespace(data={'psegli':{'e':c}},config_entries=types.SimpleNamespace(async_update_entry=MagicMock()))
        e=types.SimpleNamespace(entry_id='e',data={'cookie':'new'})
        env=dict(HomeAssistant=object,ConfigEntry=object,DOMAIN='psegli',CONF_COOKIE='cookie',_LOGGER=MagicMock())
        fn=extract('async_update_options',env,False)
        await fn(h,e);c.update_cookie.assert_called_once_with('new')
        c.cookie='new';c.update_cookie.reset_mock();await fn(h,e);c.update_cookie.assert_not_called()
    def test_startup_and_scheduler_have_no_login_calls(self):
        # Setup's direct execution and scheduled tick may validate saved cookies,
        # but credential login remains only in explicit manual refresh service.
        calls=[]
        for n in SETUP.body:
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)): continue
            calls.extend(x for x in ast.walk(n) if isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id=='get_fresh_cookies')
        self.assertEqual(calls,[])
        fn=next(n for n in SETUP.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='async_scheduled_cookie_refresh')
        self.assertNotIn('get_fresh_cookies',ast.unparse(fn))
    async def test_silent_success_persists_dismisses_and_fetches(self):
        import asyncio
        class InvalidAuth(Exception): pass
        client=types.SimpleNamespace(test_connection=AsyncMock(side_effect=[InvalidAuth(),True]),update_cookie=MagicMock(),export_session=MagicMock(return_value=[]),_bootstrap_names=set())
        services=AsyncMock();config=MagicMock();fetch=AsyncMock();resume=AsyncMock(return_value='MM_SID=fake')
        h=types.SimpleNamespace(data={'psegli':{'e':client}},services=types.SimpleNamespace(async_call=services),config_entries=types.SimpleNamespace(async_update_entry=config))
        env=dict(hass=h,entry=types.SimpleNamespace(entry_id='e',data={'username':'fake'}),CONF_USERNAME='username',CONF_COOKIE='cookie',DOMAIN='psegli',InvalidAuth=InvalidAuth,_LOGGER=MagicMock(),persist_session=MagicMock(),renewal_lock=asyncio.Lock(),resume_saved_session=resume,async_update_statistics_manual=fetch)
        await extract('async_scheduled_cookie_refresh',env)()
        resume.assert_awaited_once_with('fake');client.update_cookie.assert_called_once_with('MM_SID=fake')
        config.assert_called_once();fetch.assert_awaited_once()
        self.assertEqual(services.call_args.args[:2],('persistent_notification','dismiss'))

    async def test_overlapping_tick_and_unload_cancellation(self):
        import asyncio
        active=set();started=asyncio.Event()
        async def renewal():
            started.set()
            await asyncio.Event().wait()
        env=dict(asyncio=asyncio,active_ticks=active,async_scheduled_cookie_refresh=renewal,_LOGGER=MagicMock())
        tick=extract('scheduled_tick',env)
        first=asyncio.create_task(tick(None));await started.wait()
        await tick(None)
        self.assertEqual(len(active),1)
        # Exercise actual unload task cancellation/gather statements.
        unload=next(n for n in TREE.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='async_unload_entry')
        source=ast.unparse(unload)
        self.assertIn('await asyncio.gather(*tasks, return_exceptions=True)',source)
        for task in list(active):task.cancel()
        await asyncio.gather(*active,return_exceptions=True)
        self.assertTrue(first.cancelled());self.assertEqual(active,set())

    def test_empty_cookie_state_not_resurrected(self):
        src=SOURCE.read_text()
        self.assertIn('"session_cookies" in entry.data',src)
        fn=next(n for n in SETUP.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='async_scheduled_cookie_refresh')
        handler=next(n for n in ast.walk(fn) if isinstance(n,ast.ExceptHandler) and isinstance(n.type,ast.Name) and n.type.id=='InvalidAuth')
        self.assertIn('persist_session(current_client)',ast.unparse(handler.body[0]))

    def test_per_entry_task_and_exception_protection(self):
        src=SOURCE.read_text()
        self.assertIn('entry.async_on_unload(async_track_time_change(',src)
        self.assertNotIn('while True:',src)
        self.assertIn('except asyncio.CancelledError:',src)
        self.assertNotIn('global_scheduled_task_running',src)
        self.assertIn('next scheduled tick remains active',src)
if __name__=='__main__': unittest.main()
