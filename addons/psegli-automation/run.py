#!/usr/bin/env python3
"""PSEG Long Island Automation Addon - FastAPI Server"""

import asyncio
import logging
import os
from typing import Dict, Optional

# Set HEADED=1 to run browser in headed mode (visible) for local MFA debugging
HEADED = os.environ.get("HEADED", "").lower() in ("1", "true", "yes")
from fastapi import FastAPI, HTTPException, Form
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import uvicorn

from auto_login import get_fresh_cookies, PSEGAutoLogin
from recovery_evidence import evidence, sanitize

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="PSEG Long Island Automation", version="1.0.0")

if HEADED:
    logger.info("HEADED mode enabled - browser window will be visible for MFA debugging")

# Store in-progress MFA session (single session at a time)
_mfa_session: Optional[PSEGAutoLogin] = None
_auth_lock = asyncio.Lock()

class LoginRequest(BaseModel):
    username: str
    password: str
    fresh: bool = False  # Explicitly avoid loading saved identity, without deleting it
    restart: bool = False  # Explicitly discard a pending verification only on request
    mfa_code: Optional[str] = None  # If provided, used when MFA challenge appears
    mfa_method: Optional[str] = "sms"  # "email" or "sms" - which method to use for code delivery

class DirectVerificationRequest(BaseModel):
    username: str
    password: str


@app.post("/verify/direct-usage")
async def verify_direct_usage(request: DirectVerificationRequest):
    """Explicit diagnostic only: one direct login; never change HA credentials."""
    if _auth_lock.locked():
        return {"success": False, "status": "authentication_busy"}
    async with _auth_lock:
        if _mfa_session is not None:
            return {"success": False, "status": "verification_pending"}
        from direct_verify import DirectVerifier
        return await DirectVerifier().run(request.username, request.password)


class MfaRequest(BaseModel):
    code: str

class LoginResponse(BaseModel):
    success: bool
    diagnostics: Optional[Dict] = None
    cookies: Optional[str] = None
    error: Optional[str] = None
    mfa_required: Optional[bool] = None  # True when MFA needed - call POST /login/mfa with code


def session_response(event, reason, *, stage="preflight", outcome="denied", details=None, **kwargs):
    """Only fixed evidence crosses the response/log boundary."""
    safe = sanitize(details)
    diagnostics = evidence(event, reason, safe.get("stage", stage), outcome, safe)
    log = logger.info if outcome == "verified" else logger.warning
    log("PSEG recovery evidence %s", diagnostics)
    return LoginResponse(diagnostics=diagnostics, **kwargs)


def manual_diagnostics(browser):
    safe = sanitize(getattr(browser, "manual_rearm_diagnostics", None))
    return safe or evidence("manual_rearm", "diagnostics_unavailable")

@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "psegli-automation"}

class ResumeRequest(BaseModel):
    # Account identifier only; this endpoint never accepts credentials or OTP.
    username: str

@app.post("/session/inspect")
async def inspect_session(request: ResumeRequest):
    """Read private saved-state metadata without a browser or network operation."""
    browser = PSEGAutoLogin(email=request.username, password="", headless=not HEADED)
    return browser.saved_session_metadata()

@app.post("/session/resume", response_model=LoginResponse)
async def resume_session(request: ResumeRequest):
    """Saved-state-only SSO: no credential form, no code delivery, no MFA fallback."""
    if _auth_lock.locked():
        return session_response("resume", "authentication_busy", success=False, error="Authentication busy; resume skipped")
    async with _auth_lock:
        if _mfa_session is not None:
            return session_response("resume", "verification_pending", success=False, error="Verification pending; resume skipped")
        browser = PSEGAutoLogin(email=request.username, password="", headless=not HEADED)
        from recovery_transaction import RecoveryTransaction
        browser.recovery_diagnostics = {}
        transaction = RecoveryTransaction(browser.recovery_diagnostics, asyncio.get_running_loop().time() + 75)
        browser.transaction = transaction
        try:
            if not browser.load_storage_state():
                return session_response("resume", "no_saved_identity", stage="load_state", success=False, error="No saved identity; manual authentication required")
            async def resume_only():
                return await browser.setup_browser() and await browser.try_saved_session()
            if await asyncio.wait_for(resume_only(), timeout=75):
                details = {**getattr(browser, "resume_diagnostics", {}), **browser.recovery_diagnostics}
                return session_response("resume", "verified", outcome="verified", details=details, success=True, cookies=browser.format_cookies_for_api())
            return session_response("resume", "saved_session_rejected", details=getattr(browser, "resume_diagnostics", None), success=False, error="Saved identity cannot authenticate; no verification requested")
        except asyncio.TimeoutError:
            return session_response("resume", "timeout", outcome="unknown", details=getattr(browser, "resume_diagnostics", None), success=False, error="Saved session unavailable; no verification requested")
        except Exception:
            return session_response("resume", "operation_error", outcome="unknown", details=getattr(browser, "resume_diagnostics", None), success=False, error="Saved session unavailable; no verification requested")
        finally:
            # Bound both independent shutdown stages: never retain the auth lock
            # indefinitely if Chromium close hangs.
            for resource, method in [(browser.browser, "close"), (browser.playwright, "stop")]:
                if resource is not None:
                    try:
                        await asyncio.wait_for(getattr(resource, method)(), timeout=5)
                    except (Exception, asyncio.CancelledError):
                        pass

class RecoveryRequest(BaseModel):
    username: str
    password: str


async def rearm_after_manual(browser):
    """Only explicit authentication with fresh protected-data evidence rearms."""
    await browser.rearm_after_manual()


@app.post("/session/recover", response_model=LoginResponse)
async def recover_session(request: RecoveryRequest):
    """Opt-in caller: one ordinary primary login, never the interactive /login."""
    if _auth_lock.locked():
        return session_response("recover", "authentication_busy", success=False, error="Authentication busy; recovery skipped")
    async with _auth_lock:
        if _mfa_session is not None:
            return session_response("recover", "verification_pending", success=False, error="Verification pending; recovery skipped")
        from recovery import RecoveryGate
        from primary_recovery import primary_attempt
        gate = RecoveryGate(request.username)
        if not gate.reserve():
            return session_response("recover", "gate_blocked", success=False, error="Recovery blocked or cooling down; manual authentication may be required")
        browser = None
        stage = "browser_setup"
        try:
            browser = PSEGAutoLogin(email=request.username, password=request.password, headless=not HEADED)
            browser.unattended = True
            browser.recovery_diagnostics = {"stage": "browser_setup", "credential_clicks": 0,
                                            "credential_post_observed": False, "credential_response_completed": False}
            async def attempt():
                if not await browser.setup_browser():
                    browser.recovery_diagnostics["stage"] = "browser_setup_failed"
                    return False
                return await primary_attempt(browser)
            if await asyncio.wait_for(attempt(), timeout=90):
                cookies = browser.format_cookies_for_api()
                if cookies:
                    stage = "gate_write"
                    gate.verified()
                    return session_response("recover", "verified", outcome="verified", details=browser.recovery_diagnostics, success=True, cookies=cookies)
            return session_response("recover", "recovery_stopped", details=browser.recovery_diagnostics, success=False, error="Primary recovery stopped; manual authentication required; no code delivery requested")
        except Exception as exc:
            details = sanitize(getattr(browser, "recovery_diagnostics", None))
            reason = "timeout" if isinstance(exc, asyncio.TimeoutError) else "operation_error"
            if stage == "gate_write":
                details["stage"] = stage
                reason = "gate_write_failed"
            return session_response("recover", reason, stage=stage, outcome="unknown", details=details, success=False, error="Primary recovery uncertain; manual authentication required")
        finally:
            if browser is not None:
                await browser.cleanup()


@app.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest):
    async with _auth_lock:
        return await _login_locked(request)

async def _login_locked(request: LoginRequest):
    """Login to PSEG and return cookies. If MFA is required, returns mfa_required=true - then POST to /login/mfa with the code."""
    global _mfa_session
    try:
        logger.info("PSEG login requested")
        if _mfa_session and not request.restart:
            if _mfa_session.email != request.username:
                return LoginResponse(success=False, error="Another account has verification pending")
            return LoginResponse(success=False, mfa_required=True, error="Verification already pending; submit its code or explicitly restart")
        
        # Clear any stale MFA session
        if _mfa_session:
            try:
                await _mfa_session.cleanup()
            except Exception:
                pass
            _mfa_session = None
        
        # Use direct PSEGAutoLogin to support two-phase MFA flow
        cookie_getter = PSEGAutoLogin(
            email=request.username,
            password=request.password,
            mfa_code=request.mfa_code,
            mfa_method=request.mfa_method or "sms",
            headless=not HEADED,
        )
        cookie_getter.fresh = request.fresh
        result = await cookie_getter.get_cookies()
        
        if result == "MFA_REQUIRED":
            _mfa_session = cookie_getter
            logger.info("MFA required - waiting for code via POST /login/mfa")
            return LoginResponse(
                success=False,
                mfa_required=True,
                error="PSEG requires multi-factor authentication. Check your email or phone for the verification code, then POST to /login/mfa with the code."
            )
        
        if result:
            logger.info("Login successful, cookies obtained")
            return LoginResponse(success=True, cookies=result, diagnostics=manual_diagnostics(cookie_getter))
        else:
            logger.warning("Login failed, no cookies returned")
            return LoginResponse(success=False, error="Login failed")
            
    except Exception as e:
        logger.error("Login error (%s)", type(e).__name__)
        return LoginResponse(success=False, error="Authentication operation failed")

@app.post("/login/mfa", response_model=LoginResponse)
async def login_mfa(request: MfaRequest):
    async with _auth_lock:
        return await _login_mfa_locked(request)

async def _login_mfa_locked(request: MfaRequest):
    """Complete login after MFA - provide the verification code from your email or SMS."""
    global _mfa_session
    if not _mfa_session:
        return LoginResponse(
            success=False,
            error="No MFA session in progress. Call POST /login first, then provide the code from your email or phone here."
        )
    browser = _mfa_session
    try:
        logger.info("Completing MFA with provided code")
        cookies = await browser.continue_after_mfa(request.code)
        
        if cookies:
            logger.info("MFA successful, cookies obtained")
            await rearm_after_manual(browser)
            # Rearm performs final protected verification and may rotate/delete
            # target cookies. Never return the pre-finalization string.
            cookies = browser.format_cookies_for_api()
            return LoginResponse(success=bool(cookies), cookies=cookies or None, diagnostics=manual_diagnostics(browser))
        else:
            failure = getattr(browser, "mfa_failure", None)
            if failure in {"post_mfa_navigation", "post_mfa_readiness"}:
                error = "Verification completed, but the authenticated energy dashboard was not ready. Start a new login to retry."
            else:
                error = "Verification did not complete. Check the code or provider availability, then start a new login."
            return LoginResponse(success=False, error=error)
    except Exception as e:
        logger.error("MFA error (%s)", type(e).__name__)
        return LoginResponse(success=False, error="Authentication operation failed")
    finally:
        # Every completed/failed/cancelled attempt releases its browser. Never
        # retain an authenticated page indefinitely or resubmit an OTP silently.
        _mfa_session = None
        await browser.cleanup()

@app.post("/login-form", response_model=LoginResponse)
async def login_form(
    username: str = Form(...),
    password: str = Form(...),
    mfa_code: Optional[str] = Form(None),
    mfa_method: Optional[str] = Form("sms"),
):
    """Login endpoint that accepts form data."""
    return await login(LoginRequest(username=username, password=password, mfa_code=mfa_code, mfa_method=mfa_method))

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
