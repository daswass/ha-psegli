#!/usr/bin/env python3
"""Automated login for PSEG Long Island using the automation addon."""

import logging
import os
from typing import Optional

import aiohttp

from .const import DEFAULT_ADDON_URL
from .recovery_evidence import sanitize

logger = logging.getLogger(__name__)


class SessionCandidate(str):
    """Backward-compatible cookie candidate with independent safe milestones.

    Cookie contents never appear in repr; callers must still validate the HA
    transport. Browser verification does not mean HA acceptance/import success.
    """
    def __new__(cls, cookies, receipt):
        value = super().__new__(cls, cookies)
        value.receipt = sanitize(receipt)
        return value

    def __repr__(self):
        return '<SessionCandidate redacted>'


def _log_evidence(result, event, fallback="diagnostics_unavailable"):
    """Retain fixed evidence in HA logs without logging any response/error text.

    Legacy/untrusted responses have no server timestamp or correlation; do not
    invent those locally. Return contracts and authentication decisions are unchanged.
    """
    safe = sanitize(result.get("diagnostics") if type(result) is dict else None)
    safe["event"] = event
    safe.setdefault("reason", fallback)
    safe.setdefault("stage", "unknown")
    safe.setdefault("outcome", "unknown")
    log = logger.info if safe["outcome"] == "verified" else logger.warning
    log("PSEG recovery evidence %s", safe)

# Sentinel for MFA required - caller should use complete_mfa_login(code)
MFA_REQUIRED = "MFA_REQUIRED"

ADDON_SLUG_SUFFIX = "psegli-automation"
LOGIN_TIMEOUT = aiohttp.ClientTimeout(total=300)
HEALTH_TIMEOUT = aiohttp.ClientTimeout(total=10)

_resolved_addon_url: Optional[str] = None


async def _check_url_health(session: aiohttp.ClientSession, base_url: str) -> bool:
    """Return True when the addon health endpoint responds healthy."""
    try:
        async with session.get(f"{base_url}/health", timeout=HEALTH_TIMEOUT) as resp:
            if resp.status != 200:
                return False
            result = await resp.json()
            return result.get("status") == "healthy"
    except Exception as exc:
        logger.debug("Addon health check failed for %s: %s", base_url, exc)
        return False


async def _discover_addon_base_url() -> Optional[str]:
    """Discover the running addon via the local Supervisor socket."""
    socket_path = os.environ.get("SUPERVISOR_SOCKET")
    if not socket_path:
        return None

    try:
        connector = aiohttp.UnixConnector(path=socket_path)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(
                "http://localhost/addons",
                timeout=HEALTH_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    return None
                payload = await resp.json()
                for addon in payload.get("data", {}).get("addons", []):
                    slug = addon.get("slug", "")
                    if not slug.endswith(ADDON_SLUG_SUFFIX):
                        continue
                    if addon.get("state") != "started":
                        continue
                    host = slug.replace("_", "-")
                    return f"http://{host}:8000"
    except Exception as exc:
        logger.debug("Supervisor addon discovery failed: %s", exc)
    return None


async def get_addon_base_url(force_refresh: bool = False) -> str:
    """Resolve the addon base URL, preferring the internal Docker hostname on HA OS."""
    global _resolved_addon_url

    if _resolved_addon_url and not force_refresh:
        return _resolved_addon_url

    candidates: list[str] = []
    async with aiohttp.ClientSession() as session:
        discovered = await _discover_addon_base_url()
        if discovered:
            candidates.append(discovered)

        candidates.extend(
            [
                "http://801d8584-psegli-automation:8000",
                "http://psegli-automation:8000",
                DEFAULT_ADDON_URL,
            ]
        )

        seen: set[str] = set()
        for base_url in candidates:
            if base_url in seen:
                continue
            seen.add(base_url)
            if await _check_url_health(session, base_url):
                _resolved_addon_url = base_url
                logger.info("Using PSEG automation addon at %s", base_url)
                return base_url

    logger.warning(
        "Could not reach PSEG automation addon; falling back to %s",
        DEFAULT_ADDON_URL,
    )
    _resolved_addon_url = DEFAULT_ADDON_URL
    return DEFAULT_ADDON_URL


async def check_addon_health() -> bool:
    """Check if the addon is available and healthy."""
    base_url = await get_addon_base_url()
    async with aiohttp.ClientSession() as session:
        return await _check_url_health(session, base_url)


async def get_fresh_cookies(
    username: str,
    password: str,
    mfa_code: Optional[str] = None,
    mfa_method: str = "sms",
    fresh: bool = False,
    restart: bool = False,
) -> Optional[str]:
    """Get fresh cookies using the automation addon.

    Returns:
        Cookie string on success, MFA_REQUIRED when MFA is needed (call complete_mfa_login),
        or None on failure.
    """
    base_url = await get_addon_base_url()
    if not await check_addon_health():
        logger.warning("Addon not available or unhealthy at %s", base_url)
        return None

    login_data = {
        "username": username,
        "password": password,
        "mfa_method": mfa_method or "sms",
        "fresh": fresh,
        "restart": restart,
    }
    if mfa_code:
        login_data["mfa_code"] = mfa_code

    try:
        logger.debug("Sending login request to %s/login", base_url)
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{base_url}/login",
                json=login_data,
                timeout=LOGIN_TIMEOUT,
            ) as resp:
                logger.debug("Addon response received: status=%s", resp.status)
                if resp.status != 200:
                    logger.error("Addon request failed with status %s", resp.status)
                    return None

                result = await resp.json()
                logger.debug("Addon response received")
                _log_evidence(result, "manual_rearm")
                if result.get("success") and result.get("cookies"):
                    logger.debug("Successfully obtained cookies from addon")
                    return result["cookies"]
                if result.get("mfa_required"):
                    logger.info(
                        "PSEG MFA required - use complete_mfa_login(code) with code from email or SMS"
                    )
                    return MFA_REQUIRED
                logger.error("Addon login failed; response details suppressed")
                return None
    except Exception:
        _log_evidence(None, "manual_rearm", "transport_error")
        return None


async def complete_mfa_login(code: str) -> Optional[str]:
    """Complete login after MFA - provide the verification code from your email or SMS."""
    base_url = await get_addon_base_url()
    try:
        logger.debug("Sending MFA code to %s/login/mfa", base_url)
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{base_url}/login/mfa",
                json={"code": code},
                timeout=LOGIN_TIMEOUT,
            ) as resp:
                if resp.status == 200:
                    result = await resp.json()
                    _log_evidence(result, "manual_rearm")
                    if result.get("success") and result.get("cookies"):
                        logger.debug("MFA successful, cookies obtained")
                        return result["cookies"]
                logger.error("MFA failed; response details suppressed")
                return None
    except Exception:
        _log_evidence(None, "manual_rearm", "transport_error")
        return None


async def resume_saved_session(username: str) -> Optional[str]:
    """Ask only the explicit no-credentials/no-MFA browser resume endpoint."""
    base_url = await get_addon_base_url()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{base_url}/session/resume",
                                    json={"username": username},
                                    timeout=aiohttp.ClientTimeout(total=90)) as response:
                if response.status != 200:
                    _log_evidence(None, "resume", "http_error")
                    return None
                result = await response.json()
                _log_evidence(result, "resume")
                cookies = result.get("cookies") if result.get("success") else None
                return SessionCandidate(cookies, result.get("diagnostics")) if isinstance(cookies, str) and cookies.strip() else None
    except TimeoutError:
        _log_evidence(None, "resume", "timeout")
        return None
    except Exception:
        _log_evidence(None, "resume", "transport_error")
        return None


async def recover_session(username: str, password: str) -> Optional[str]:
    """Request one breaker-governed PRIMARY recovery, without fallback/retry.

    The addon owns the persistent account breaker and cooldown. Never interpret
    an uncertain response as permission to try /login or another addon host.
    """
    try:
        base_url = await get_addon_base_url()
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{base_url}/session/recover",
                json={"username": username, "password": password},
                timeout=LOGIN_TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    _log_evidence(None, "recover", "http_error")
                    return None
                result = await response.json()
                _log_evidence(result, "recover")
                if not isinstance(result, dict) or result.get("success") is not True:
                    return None
                cookies = result.get("cookies")
                return SessionCandidate(cookies, result.get("diagnostics")) if isinstance(cookies, str) and cookies.strip() else None
    except TimeoutError:
        _log_evidence(None, "recover", "timeout")
        return None
    except Exception:
        # Do not log response bodies, exception text, credentials or cookies.
        _log_evidence(None, "recover", "transport_error")
        return None
