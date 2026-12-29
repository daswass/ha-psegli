"""The PSEG Long Island integration."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from functools import wraps

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, CONF_USERNAME, CONF_PASSWORD, CONF_COOKIE, CONF_MFA_METHOD
from .psegli import InvalidAuth, PSEGLIClient
from .session import SessionLock
from .statistics import async_import_usage, date_windows, directional_points, validate_window, LOCAL_TIME
from .auto_login import get_fresh_cookies, complete_mfa_login, check_addon_health, MFA_REQUIRED, resume_saved_session, recover_session

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = []

REFRESH_COOKIE_SCHEMA = vol.Schema({
    vol.Optional("fresh", default=False): vol.Boolean(),
    vol.Optional("restart", default=False): vol.Boolean(),
})


def session_transaction(function):
    """Serialize lifecycle work with the same lock as service transactions."""
    @wraps(function)
    async def serialized(hass, entry):
        lock = hass.data.setdefault(DOMAIN, {}).setdefault("statistics_lock", SessionLock())
        async with lock:
            return await function(hass, entry)
    return serialized

async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the PSEG Long Island component."""
    return True

@session_transaction
async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up PSEG Long Island from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    
    # Get credentials from config entry
    username = entry.data.get(CONF_USERNAME)
    password = entry.data.get(CONF_PASSWORD)
    cookie = entry.data.get(CONF_COOKIE, "")
    
    if not username or not password:
        _LOGGER.error("No username/password provided")
        return False
    
    # Only an explicit config flow or refresh_cookie action may start MFA.
    # Startup retries must not repeatedly send verification messages.
    if not cookie:
        _LOGGER.warning("PSEG authentication required; startup will not request a verification code")

    # Create client (cookie may be empty if MFA pending - enter_mfa_code will update it)
    client = PSEGLIClient(cookie or "")
    if ("session_cookies" in entry.data
            and entry.data.get("session_cookie_source") == cookie):
        client.restore_session(entry.data["session_cookies"])
        client._bootstrap_names = set(entry.data.get("session_bootstrap_names", []))
    hass.data[DOMAIN][entry.entry_id] = client
    
    # Test connection only when we have a cookie (skip when MFA pending)
    if cookie:
        try:
            await client.test_connection()
            _LOGGER.debug("PSEG connection test successful")
        except InvalidAuth as e:
            _LOGGER.error("Authentication failed: %s", e)
            _LOGGER.warning("PSEG authentication required; use Configure or refresh_cookie once")
        except ConnectionError:
            _LOGGER.warning("PSEG unavailable during setup; manual recovery retained")
    
    # Create coordinator for automatic updates (like Opower)
    coordinator = PSEGCoordinator(hass, entry, client)
    entry.runtime_data = coordinator
    
    # Store coordinator reference in hass.data for proper cleanup
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}
    hass.data[DOMAIN]['coordinator'] = coordinator
    
    # Listen for config changes (when user updates cookie via options)
    entry.async_on_unload(entry.add_update_listener(async_update_options))

    # An already-running options flow may update the entry during startup's
    # validation await, before this listener exists. Reconcile its latest raw
    # cookie now, after HTTP work has drained and while setup still owns the
    # transaction; do not make an additional authentication request.
    latest_cookie = entry.data.get(CONF_COOKIE, "")
    if client.cookie != latest_cookie:
        client.update_cookie(latest_cookie)

    def persist_session(current_client):
        # An options/config-flow update can land while requests is in flight.
        # Do not attach the old jar to the new raw cookie; its listener applies
        # that cookie after acquiring this transaction's lock.
        if current_client.cookie != entry.data.get(CONF_COOKIE, ""):
            return
        state = current_client.export_session()
        if (state != entry.data.get("session_cookies")
                or current_client.cookie != entry.data.get("session_cookie_source")
                or set(entry.data.get("session_bootstrap_names", [])) != current_client._bootstrap_names):
            hass.config_entries.async_update_entry(entry, data={**entry.data, "session_cookies": state, "session_cookie_source": current_client.cookie, "session_bootstrap_names": list(current_client._bootstrap_names)})

    persist_session(client)

    # One task-owned lock covers requests, cookie replacement, private state,
    # Chart context and recorder offsets. Nested service helpers reuse ownership.
    statistics_lock = hass.data[DOMAIN].setdefault("statistics_lock", SessionLock())

    def session_service(function):
        @wraps(function)
        async def active_service(*args, **kwargs):
            async with statistics_lock:
                # Queued callbacks from an unloaded entry must not operate
                # on a replacement client or write stale private state.
                if hass.data.get(DOMAIN, {}).get(entry.entry_id) is not client:
                    return
                try:
                    return await function(*args, **kwargs)
                finally:
                    # Includes rejected responses and drained cancelled HTTP
                    # work. Never lose a rotation/deletion on those paths.
                    persist_session(client)
        return active_service

    async def async_update_statistics_manual(call: Any) -> None:
        """Import chronological, committed windows through the present."""
        if not hass.is_running:
            _LOGGER.info("Deferring PSEG statistics until Home Assistant is running")
            return False
        days_back = call.data.get("days_back", 0)
        exports_only = call.data.get("exports_only", False)
        if isinstance(days_back, bool) or not isinstance(days_back, int) or not 0 <= days_back <= 365:
            raise ValueError("days_back must be an integer from 0 through 365")
        if not isinstance(exports_only, bool):
            raise ValueError("exports_only must be a boolean")
        async with statistics_lock:
            current_client = hass.data.get(DOMAIN, {}).get(entry.entry_id)
            if current_client is None or current_client is not client:
                return
            end = datetime.now(LOCAL_TIME)
            start = end - timedelta(days=days_back or 1)
            counts = {}
            try:
                for window_start, window_end in date_windows(start, end):
                    historical = await current_client.get_usage_data(
                        start_date=window_start, end_date=window_end)
                    chart = historical.get("chart_data", {})
                    validate_window(chart, window_start, window_end)
                    if not directional_points(chart, exports_only=exports_only):
                        raise ValueError("PSEG returned no matching energy series; backfill stopped")
                    async with asyncio.timeout(120):
                        imported = await async_import_usage(hass, chart, exports_only=exports_only)
                    for statistic_id, count in imported.items():
                        counts[statistic_id] = counts.get(statistic_id, 0) + count
            except ValueError as err:
                raise HomeAssistantError(f"PSEG statistics update stopped: {err}") from err
            finally:
                persist_session(current_client)
            _LOGGER.info("PSEG statistics committed (days_back=%d): %s", days_back, counts)
            return bool(counts)

    # Register the manual service
    hass.services.async_register(
        DOMAIN,
        "update_statistics",
        async_update_statistics_manual
    )
    
    # Register the cookie refresh service
    @session_service
    async def async_refresh_cookie(call: Any) -> None:
        """Manually refresh the PSEG authentication cookie."""
        _LOGGER.debug("Cookie refresh service called")
        source_cookie = entry.data.get(CONF_COOKIE, "")
        
        try:
            username = entry.data.get(CONF_USERNAME)
            password = entry.data.get(CONF_PASSWORD)
            
            if not username or not password:
                _LOGGER.error("No credentials available for cookie refresh")
                return
            
            _LOGGER.debug("Attempting to refresh cookie via addon...")
            
            # Check if addon is healthy before attempting refresh
            if not await check_addon_health():
                _LOGGER.error("Addon not available or unhealthy, cannot refresh cookie")
                return
            
            # Attempt to get fresh cookies
            mfa_method = entry.data.get(CONF_MFA_METHOD, "sms")
            cookies = await get_fresh_cookies(username, password, mfa_method=mfa_method,
                                              fresh=call.data.get("fresh", False),
                                              restart=call.data.get("restart", False))
            if entry.data.get(CONF_COOKIE, "") != source_cookie:
                return  # A newer config-flow/options cookie takes precedence.
            
            if cookies == MFA_REQUIRED:
                channel = "phone" if mfa_method == "sms" else "email"
                _LOGGER.warning("PSEG requires MFA - check %s for code, then call enter_mfa_code service", channel)
                await hass.async_create_task(
                    hass.services.async_call(
                        "persistent_notification",
                        "create",
                        {
                            "title": "PSEG Integration: MFA Required",
                            "message": f"PSEG sent a verification code to your {channel}. Check your {channel}, then go to Developer Tools > Services and call 'PSEG Long Island: Enter MFA Code' with the code. Or go to Settings > Integrations > PSEG Long Island > Configure (⋮) > Options, leave cookie empty, Submit, and enter the code there.",
                            "notification_id": "psegli_mfa_required",
                        },
                    )
                )
            elif cookies:
                # Cookies are already in string format from addon
                cookie_string = cookies
                
                # Get the actual client instance from hass.data
                current_client = hass.data[DOMAIN][entry.entry_id]
                
                # Update the client with new cookie
                current_client.update_cookie(cookie_string)
                
                # Coordinator and services deliberately share this one client.
                
                _LOGGER.debug("✅ Updated client session headers")
                
                # Update the config entry
                hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_COOKIE: cookie_string, "session_cookies": current_client.export_session(), "session_cookie_source": cookie_string, "session_bootstrap_names": list(current_client._bootstrap_names)},
                )
                
                _LOGGER.debug("✅ Updated config entry with new cookie")
                _LOGGER.debug("Successfully refreshed cookie via addon")
                
                # Test the new cookie
                await current_client.test_connection()
                persist_session(current_client)
                _LOGGER.debug("New cookie validation successful")
                
                # Fetch and save energy data with the new cookie
                try:
                    await async_update_statistics_manual(type("Call", (), {"data": {"days_back": 0}})())
                    _LOGGER.debug("Energy data saved after cookie refresh")
                except Exception as stats_err:
                    _LOGGER.warning("Statistics update after refresh failed: %s", stats_err)
                
                # Create a success notification
                await hass.async_create_task(
                    hass.services.async_call(
                        "persistent_notification",
                        "create",
                        {
                            "title": "PSEG Integration: Cookie Refreshed",
                            "message": "Successfully refreshed your PSEG authentication cookie. The integration should now work properly.",
                            "notification_id": "psegli_cookie_refreshed",
                        },
                    )
                )
                
            else:
                _LOGGER.error("Addon failed to provide fresh cookies")
                # Create an error notification
                await hass.async_create_task(
                    hass.services.async_call(
                        "persistent_notification",
                        "create",
                        {
                            "title": "PSEG Integration: Cookie Refresh Failed",
                            "message": "Failed to refresh your PSEG authentication cookie. Please check the addon status or provide a cookie manually.",
                            "notification_id": "psegli_cookie_refresh_failed",
                        },
                    )
                )
                
        except Exception as e:
            _LOGGER.error("Failed to refresh cookie: %s", e)
            # Create an error notification
            await hass.async_create_task(
                hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {
                        "title": "PSEG Integration: Cookie Refresh Error",
                        "message": f"Error refreshing your PSEG authentication cookie: {e}",
                        "notification_id": "psegli_cookie_refresh_error",
                    },
                )
            )
    
    hass.services.async_register(
        DOMAIN,
        "refresh_cookie",
        async_refresh_cookie,
        schema=REFRESH_COOKIE_SCHEMA,
    )
    
    @session_service
    async def async_enter_mfa_code(call: Any) -> None:
        """Complete MFA by entering the verification code from email or SMS."""
        source_cookie = entry.data.get(CONF_COOKIE, "")
        code = call.data.get("code", "").strip()
        if not code:
            _LOGGER.error("No MFA code provided")
            return
        if not await check_addon_health():
            _LOGGER.error("Addon not available - cannot complete MFA")
            return
        cookies = await complete_mfa_login(code)
        if entry.data.get(CONF_COOKIE, "") != source_cookie:
            return
        if cookies:
            if entry.entry_id in hass.data.get(DOMAIN, {}):
                current_client = hass.data[DOMAIN][entry.entry_id]
                current_client.update_cookie(cookies)
                state = current_client.export_session()
                bootstrap_names = list(current_client._bootstrap_names)
            else:
                state, bootstrap_names = [], []
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_COOKIE: cookies,
                             "session_cookies": state, "session_cookie_source": cookies,
                             "session_bootstrap_names": bootstrap_names},
            )
            await hass.services.async_call(
                "persistent_notification",
                "dismiss",
                {"notification_id": "psegli_auth_required"},
            )
            # Fetch and save energy data now that we have a valid cookie
            try:
                await async_update_statistics_manual(type("Call", (), {"data": {"days_back": 0}})())
                _LOGGER.info("Energy data saved after MFA")
            except Exception as stats_err:
                _LOGGER.warning("Statistics update after MFA failed: %s", stats_err)
            msg = "Successfully completed MFA. Your PSEG integration is now working."
            if entry.entry_id not in hass.data.get(DOMAIN, {}):
                msg += " Reload the integration (Settings > Integrations > PSEG Long Island > Reload) to start using it."
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": "PSEG Integration: MFA Complete",
                    "message": msg,
                    "notification_id": "psegli_mfa_complete",
                },
            )
            _LOGGER.info("MFA completed successfully")
        else:
            _LOGGER.error("MFA failed - code may be invalid or session expired")
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": "PSEG Integration: MFA Failed",
                    "message": "MFA verification failed. The code may be invalid or expired. Try refresh_cookie again, then enter the new code.",
                    "notification_id": "psegli_mfa_failed",
                },
            )
    
    hass.services.async_register(
        DOMAIN,
        "enter_mfa_code",
        async_enter_mfa_code
    )
    
    renewal_lock = asyncio.Lock()

    async def async_validate_renewal(current_client, cookies, source_cookie, unchanged=None):
        """Stage a candidate under transaction ownership; roll back if uncommitted."""
        previous_state = current_client.export_session()
        previous_bootstrap = current_client._bootstrap_names.copy()
        accepted = False
        current_client.update_cookie(cookies)
        try:
            await current_client.test_connection()
            receipt = getattr(cookies, "receipt", {})
            if receipt.get("operation_id"):
                # New transaction candidates must work through HA's own hourly
                # chart context, not only the browser's protected GET. Parsing
                # failure is a data failure, never permission for another login.
                try:
                    candidate_data = await current_client.get_usage_data()
                except Exception:
                    # The legacy client can label malformed chart JSON as
                    # InvalidAuth. A chart-stage failure after dashboard success
                    # is not sufficient evidence to submit more credentials.
                    raise HomeAssistantError("PSEG hourly candidate validation failed; no login retry") from None
                if not directional_points(candidate_data.get("chart_data", {})):
                    raise ValueError("Candidate has no supported hourly energy")
            accepted = (entry.data.get(CONF_COOKIE, "") == source_cookie
                        and (unchanged is None or unchanged()))
            if accepted and receipt.get("operation_id"):
                _LOGGER.info("PSEG transaction milestone operation=%s phase=ha_accepted", receipt["operation_id"])
            return accepted
        except InvalidAuth:
            return False
        except Exception as exc:
            # Do not conflate transport/parser/recorder failures with an
            # authentication rejection or fall through to a credential attempt.
            raise HomeAssistantError("PSEG candidate validation failed outside authentication; no login retry") from None
        finally:
            if not accepted:
                # test_connection drains cancelled executor work first. Restore
                # the original source and exact scoped jar (including deletions
                # from its failed check), not reconstructed bootstrap cookies.
                # A newer options cookie remains untouched in the config entry
                # and its listener applies it after this transaction releases.
                current_client.update_cookie(source_cookie)
                current_client.restore_session(previous_state)
                current_client._bootstrap_names = previous_bootstrap

    # Set up scheduled cookie refresh at XX:00 and XX:30
    @session_service
    async def async_scheduled_cookie_refresh() -> None:
        """Refresh data using the saved session; never send unattended MFA codes."""
        current_client = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if current_client is None:
            return
        source_cookie = current_client.cookie
        # Config flows can update data/options without acquiring our lock. Take
        # a complete snapshot so a late result cannot overwrite newer settings,
        # credentials, or an opt-out even when the raw cookie is unchanged.
        source_data = dict(entry.data)
        source_options = dict(getattr(entry, "options", {}))

        def unchanged():
            return (dict(entry.data) == source_data
                    and dict(getattr(entry, "options", {})) == source_options)

        if entry.data.get(CONF_COOKIE, "") != source_cookie:
            return  # Let the waiting options listener apply its newer cookie.
        try:
            await current_client.test_connection()
        except InvalidAuth:
            unchanged_before_persist = unchanged()
            persist_session(current_client)
            # Persisting the failed check's jar is our own update; preserve it
            # in the snapshot, but never absorb an external change.
            if not unchanged_before_persist:
                return
            source_data = dict(entry.data)
            # Bounded to one saved-state-only attempt per scheduled tick. Never
            # call /login here. Credential recovery is separately opt-in and
            # governed by the addon's persistent account-specific breaker.
            if not renewal_lock.locked():
                async with renewal_lock:
                    cookies = await resume_saved_session(source_data.get(CONF_USERNAME, ""))
                    if not unchanged():
                        return
                    accepted = False
                    if cookies:
                        accepted = await async_validate_renewal(current_client, cookies, source_cookie, unchanged)
                    if not unchanged():
                        return
                    if (not accepted
                            and source_options.get("allow_credential_recovery", False) is True
                            and source_data.get(CONF_USERNAME)
                            and source_data.get("password")):
                        cookies = await recover_session(source_data[CONF_USERNAME], source_data["password"])
                        if not unchanged():
                            return
                        if cookies:
                            accepted = await async_validate_renewal(current_client, cookies, source_cookie, unchanged)
                    if accepted:
                        hass.config_entries.async_update_entry(entry, data={
                            **entry.data, CONF_COOKIE: cookies,
                            "session_cookie_source": cookies,
                            "session_cookies": current_client.export_session(),
                            "session_bootstrap_names": list(current_client._bootstrap_names)})
                        await hass.services.async_call("persistent_notification", "dismiss",
                            {"notification_id": "psegli_auth_required"})
                        committed = await async_update_statistics_manual(type("Call", (), {"data": {"days_back": 0}})())
                        receipt = getattr(cookies, "receipt", {})
                        if committed and receipt.get("operation_id"):
                            _LOGGER.info("PSEG transaction milestone operation=%s phase=import_committed", receipt["operation_id"])
                        return
            if not unchanged():
                return
            _LOGGER.warning("PSEG session expired; manual reauthentication required. "
                            "No further automatic credential attempt will be made this tick.")
            await hass.services.async_call(
                "persistent_notification", "create",
                {"title": "PSEG authentication required",
                 "message": "Saved-session renewal could not authenticate. Use PSEG Long Island Configure "
                            "or refresh_cookie once to sign in. Automatic credential recovery "
                            "is disabled unless opted in and allowed by the addon safety breaker.",
                 "notification_id": "psegli_auth_required"},
            )
            return
        except Exception:
            _LOGGER.warning("PSEG session check failed; not starting another login")
            return
        if not unchanged():
            return
        persist_session(current_client)
        await async_update_statistics_manual(type("Call", (), {"data": {"days_back": 0}})())

    from homeassistant.helpers.event import async_track_time_change

    active_ticks = set()
    hass.data[DOMAIN].setdefault("scheduled_tasks", {})[entry.entry_id] = active_ticks

    async def scheduled_tick(now):
        task = asyncio.current_task()
        if active_ticks:
            return
        active_ticks.add(task)
        try:
            await async_scheduled_cookie_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("PSEG scheduled update failed; next scheduled tick remains active")
        finally:
            active_ticks.discard(task)

    entry.async_on_unload(async_track_time_change(
        hass, scheduled_tick, minute=[0, 30], second=0))
    _LOGGER.info("PSEG session safety active: credential recovery requires explicit opt-in")

    return True

class PSEGCoordinator(DataUpdateCoordinator):
    """Handle fetching PSEG data and updating statistics (like Opower)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: PSEGLIClient):
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name="PSEG",
            # No automatic updates - only manual and scheduled
            update_interval=None,
        )
        self.entry = entry
        self.client = client


    async def _async_update_data(self):
        """Fetch data from PSEG and update statistics."""
        try:
            # This ensures both manual and automatic updates use identical code paths
            await self.hass.services.async_call(
                DOMAIN,
                "update_statistics",
                {"days_back": 0},
                blocking=True
            )
            
            # Return a simple success indicator since the service handles the actual work
            return {"status": "success"}
                
        except InvalidAuth as e:
            _LOGGER.error("Authentication failed during coordinator update: %s", e)
            _LOGGER.debug("Cookie refresh will be attempted at the next scheduled time (XX:00 or XX:30)")
            
            # Create a persistent notification to alert the user
            await self.hass.async_create_task(
                self.hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {
                        "title": "PSEG Integration: Authentication Failed",
                        "message": f"Your PSEG cookie has expired. Cookie refresh will be attempted at the next scheduled time (XX:00 or XX:30).\n\nError: {e}",
                        "notification_id": "psegli_auth_failed",
                    },
                )
            )
            raise UpdateFailed(f"Authentication failed: {e}")
        except Exception as e:
            _LOGGER.error("Failed to update PSEG data: %s", e)
            raise UpdateFailed(f"Failed to update PSEG data: {e}")

@session_transaction
async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Update options for PSEG Long Island."""
    client = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    cookie = entry.data.get(CONF_COOKIE, "")
    if client is not None and cookie != client.cookie:
        client.update_cookie(cookie)
        hass.config_entries.async_update_entry(entry, data={**entry.data, "session_cookies": client.export_session(), "session_cookie_source": cookie, "session_bootstrap_names": list(client._bootstrap_names)})
        _LOGGER.debug("Applied updated PSEG session to running client")


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    # Cancel/drain ticks before acquiring their lock; otherwise unload could
    # deadlock waiting for a cancelled executor owner to finish.
    tasks = hass.data.get(DOMAIN, {}).get("scheduled_tasks", {}).pop(entry.entry_id, set())
    for task in list(tasks):
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    # Coordinator shutdown may wait for a service task that needs the lock.
    if entry.runtime_data:
        await entry.runtime_data.async_shutdown()
    lock = hass.data.setdefault(DOMAIN, {}).setdefault("statistics_lock", SessionLock())
    async with lock:
        hass.data[DOMAIN].pop('coordinator', None)
        hass.data[DOMAIN].pop(entry.entry_id, None)
        hass.services.async_remove(DOMAIN, "update_statistics")
        hass.services.async_remove(DOMAIN, "refresh_cookie")
        hass.services.async_remove(DOMAIN, "enter_mfa_code")
    
    return True
