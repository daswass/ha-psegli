"""Load the whole integration with inert HA interfaces, not extracted AST only."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class IntegrationImport(unittest.TestCase):
    def test_full_module_import_evaluates_schemas(self):
        names = ['homeassistant', 'homeassistant.config_entries', 'homeassistant.const',
                 'homeassistant.core', 'homeassistant.exceptions', 'homeassistant.helpers',
                 'homeassistant.helpers.update_coordinator']
        modules = {name: types.ModuleType(name) for name in names}
        modules['homeassistant.config_entries'].ConfigEntry = object
        modules['homeassistant.const'].Platform = object
        modules['homeassistant.core'].HomeAssistant = object
        modules['homeassistant.core'].callback = lambda fn: fn
        modules['homeassistant.exceptions'].ConfigEntryAuthFailed = type('ConfigEntryAuthFailed', (Exception,), {})
        modules['homeassistant.exceptions'].HomeAssistantError = Exception
        modules['homeassistant.helpers.update_coordinator'].DataUpdateCoordinator = object
        modules['homeassistant.helpers.update_coordinator'].UpdateFailed = Exception
        login = types.ModuleType('_integration_smoke.auto_login')
        for name in ['get_fresh_cookies', 'complete_mfa_login', 'check_addon_health', 'resume_saved_session', 'recover_session']:
            setattr(login, name, lambda *a, **kw: None)
        login.MFA_REQUIRED = 'MFA_REQUIRED'
        modules[login.__name__] = login
        source = Path(__file__).parents[1] / 'custom_components/psegli/__init__.py'
        spec = importlib.util.spec_from_file_location('_integration_smoke', source, submodule_search_locations=[str(source.parent)])
        module = importlib.util.module_from_spec(spec)
        modules[spec.name] = module
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
            self.assertEqual(module.REFRESH_COOKIE_SCHEMA({}), {'fresh': False, 'restart': False})
