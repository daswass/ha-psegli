#!/usr/bin/env python3
"""
PSEG Long Island Auto Login Addon
Uses realistic browsing pattern to avoid detection and obtain authentication cookies.
"""

import asyncio
import logging
import random
import time
import os
import json
import hashlib
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from typing import Optional, Dict, Any, List
from playwright.async_api import async_playwright, Browser, Page, BrowserContext

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
_LOGGER = logging.getLogger(__name__)

class PSEGAutoLogin:
    """PSEG Long Island automated login using realistic browsing pattern."""
    
    def __init__(
        self,
        email: str,
        password: str,
        mfa_code: Optional[str] = None,
        mfa_method: str = "sms",  # "email" or "sms"
        headless: bool = True,
    ):
        """Initialize PSEG auto login."""
        self.email = email
        self.password = password
        self.mfa_code = mfa_code
        self.mfa_method = mfa_method.lower() if mfa_method else "sms"
        self.headless = headless
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self.login_cookies = {}
        self.exceptional_dashboard_data = None
        self.target_cookies = []
        self.failure_stage = "initialization"
        self.mfa_failure = None
        self._mfa_send_attempted = False
        self._mfa_factor_attempted = False
        self._mfa_otp_attempted = False
        self.fresh = False
        self.unattended = False
        self.resume_diagnostics = {}
        from recovery_transaction import RecoveryTransaction
        self.recovery_diagnostics = {}
        self.transaction = RecoveryTransaction(self.recovery_diagnostics, 0)
        self.state_path = Path("/data/sessions") / (hashlib.sha256(email.strip().lower().encode()).hexdigest() + ".json")
        
        # URLs for the realistic browsing flow
        self.brave_search_url = "https://search.brave.com/search?q=pseg+long+island&source=desktop"
        self.pseg_main_url = "https://www.psegliny.com/"
        self.login_page_url = "https://myaccount.psegliny.com/user/login"
        self.id_domain = "https://id.myaccount.psegliny.com/"
        self.dashboard_url = "https://myaccount.psegliny.com/dashboards"
        self.exceptional_dashboard = "https://myaccount.psegliny.com/dashboards/exceptionaldashboard"
        self.mysmartenergy_redirect = "https://myaccount.psegliny.com/LI/Header/RedirectMDMWidget"
        self.final_dashboard = "https://mysmartenergy.psegliny.com/Dashboard"
    
    def load_storage_state(self):
        """Read only this account's private Playwright state; never log its content."""
        try:
            if self.state_path.is_symlink() or self.state_path.parent.is_symlink():
                return None
            if self.state_path.stat().st_mode & 0o077:
                return None
            state = json.loads(self.state_path.read_text())
            if not isinstance(state, dict) or not isinstance(state.get("cookies"), list) or not isinstance(state.get("origins"), list):
                return None
            return state
        except (OSError, ValueError):
            return None

    async def capture_verified_session(self) -> bool:
        """Validate dashboard structure before exporting or persisting credentials."""
        target = urlparse(self.page.url)
        if (target.scheme != "https" or target.hostname != "mysmartenergy.psegliny.com"
                or target.port not in (None, 443) or target.username is not None
                or target.path.rstrip("/") != "/Dashboard"):
            return False
        token = self.page.locator('input[name="__RequestVerificationToken"]').first
        if not await token.count() or not (await token.input_value(timeout=1000)).strip():
            return False
        cookies = await self.context.cookies([self.final_dashboard])
        if not any(c["name"] == "MM_SID" and c["value"] for c in cookies):
            return False
        if self.unattended:
            from direct_verify import DirectVerifier
            if not await DirectVerifier().protected(self.context):
                return False
            # APIRequestContext shares the browser jar; verification can rotate
            # or delete cookies. Export only the post-verification snapshot.
            cookies = await self.context.cookies([self.final_dashboard])
            if not any(c["name"] == "MM_SID" and c["value"] for c in cookies):
                return False
        state = await self.context.storage_state()
        # One authoritative post-verification snapshot supplies BOTH durable
        # state and handoff values. The earlier scoped-cookie lookup identifies
        # applicable scopes, not values that might rotate during storage_state.
        scopes = {(c.get("name"), c.get("domain"), c.get("path")) for c in cookies}
        cookies = [c for c in state.get("cookies", []) if
                   (c.get("name"), c.get("domain"), c.get("path")) in scopes]
        if len([c for c in cookies if c.get("name") == "MM_SID" and c.get("value")]) != 1:
            return False
        if len([c for c in cookies if c.get("name") == "__RequestVerificationToken"]) > 1:
            return False
        if self.state_path.parent.is_symlink():
            raise ValueError("Private session directory cannot be a symlink")
        self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.state_path.parent, 0o700)
        fd, temp = tempfile.mkstemp(prefix=".session-", dir=self.state_path.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(state, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.state_path)
            directory = os.open(self.state_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        self.target_cookies = cookies
        self.login_cookies = {c["name"]: c["value"] for c in cookies}
        return True

    async def finalize_session(self):
        """Shared manual/automatic protected check and post-rotation snapshot."""
        from direct_verify import DirectVerifier
        from recovery_transaction import finalize_verified_session
        verifier = DirectVerifier()
        async def verify():
            result = await verifier.protected(self.context)
            self.protected_reason = getattr(verifier, "protected_reason", "protected_unavailable")
            return result
        async def capture():
            # Verification already ran against this context. Capture without
            # issuing another protected request that could rotate the snapshot.
            previous = self.unattended
            self.unattended = False
            try:
                return await self.capture_verified_session()
            finally:
                self.unattended = previous
        return await finalize_verified_session(self, verify, capture)

    async def wait_for_verified_dashboard(self, timeout=20) -> bool:
        """Wait for authentication evidence, not an idle analytics network.

        Only read-only verification is retried. Never resubmit forms or navigate
        on a timeout, and never persist a URL-only or partially loaded session.
        """
        async def verify():
            while True:
                if await self.finalize_session():
                    return True
                await asyncio.sleep(0.25)

        self.failure_stage = "energy_dashboard_readiness"
        try:
            return await asyncio.wait_for(verify(), timeout=timeout)
        except asyncio.TimeoutError:
            _LOGGER.warning("Dashboard authentication evidence not ready")
            return False

    def saved_session_metadata(self):
        """Allowlisted metadata only; never return identity-bearing values/keys."""
        try:
            state = self.load_storage_state()
            if state is None:
                return {"saved_state_available": False}
            if (any(not isinstance(c, dict) for c in state["cookies"])
                    or any(not isinstance(o, dict)
                           or not isinstance(o.get("localStorage", []), list)
                           or not isinstance(o.get("indexedDB", []), list)
                           for o in state["origins"])):
                return {"saved_state_available": True, "metadata_status": "invalid_structure"}
            allowed_hosts = {"psegliny.com", "myaccount.psegliny.com",
                             "id.myaccount.psegliny.com", "mysmartenergy.psegliny.com"}
            cookies = []
            for c in state["cookies"]:
                domain = str(c.get("domain", "")).lstrip(".")
                expiry = c.get("expires")
                cookies.append({
                    "name": c.get("name") if c.get("name") in {
                        "MM_SID", "__RequestVerificationToken", "sid", "idx", "JSESSIONID"} else "other",
                    "domain": domain if domain in allowed_hosts else "other",
                    "root_path": c.get("path") == "/",
                    "persistent": isinstance(expiry, (int, float)) and expiry > 0,
                    "expired": isinstance(expiry, (int, float)) and 0 < expiry <= time.time(),
                })
            return {"saved_state_available": True, "cookies": cookies,
                    "origin_count": len(state["origins"]),
                    "local_storage_entry_count": sum(len(o.get("localStorage", [])) for o in state["origins"]),
                    "indexed_db_entry_count": sum(len(o.get("indexedDB", [])) for o in state["origins"]),
                    "session_storage_persisted": False}
        except Exception:
            # Observation must never prevent the existing authentication flow.
            return {"saved_state_available": False, "metadata_status": "unavailable"}

    def safe_page_location(self):
        """Return fixed categories, never provider path/query/fragment or page text."""
        u = urlparse(self.page.url)
        if u.hostname == "mysmartenergy.psegliny.com":
            return "energy_dashboard" if u.path.rstrip("/") == "/Dashboard" else "energy_other"
        if u.hostname == "id.myaccount.psegliny.com":
            return "identity_provider"
        if u.hostname == "myaccount.psegliny.com":
            return "account_dashboard" if u.path.startswith("/dashboards") else "account_other"
        return "other"

    def observe_http_status(self, response, key):
        """A failed observation must never prevent authentication."""
        try:
            status = response.status if response is not None else None
            if type(status) is int and 100 <= status <= 599:
                self.resume_diagnostics[key] = status
        except Exception:
            pass

    async def safe_auth_page_evidence(self):
        """Fixed booleans only: never export DOM text, URLs, token or field values."""
        evidence = {"location": self.safe_page_location()}
        try:
            evidence["password_form_present"] = bool(await self.page.locator(
                'input[type="password"]').count())
            evidence["otp_form_present"] = bool(await self.page.locator(
                'input[autocomplete="one-time-code"], input[name="credentials.passcode"], input[name="passcode"]').count())
            evidence["alert_present"] = bool(await self.page.locator(
                '[role="alert"], .o-form-error-container').count())
        except Exception:
            evidence["inspection_unavailable"] = True
        return evidence

    @staticmethod
    def is_account_dashboard(url):
        """Exact trusted account landing route, never a substring match."""
        target = urlparse(str(url))
        return (target.scheme == "https" and target.hostname == "myaccount.psegliny.com"
                and target.port in (None, 443) and target.username is None
                and (target.path.rstrip("/") == "/dashboards"
                     or target.path.startswith("/dashboards/")))

    async def try_saved_session(self) -> bool:
        self.resume_diagnostics = {"stage": "load_state", **self.saved_session_metadata()}
        if not self.load_storage_state():
            return False
        try:
            self.resume_diagnostics["stage"] = "energy_dashboard"
            response = await self.page.goto(self.final_dashboard, wait_until="domcontentloaded", timeout=20000)
            self.observe_http_status(response, "direct_http_status")
            self.resume_diagnostics["direct_location"] = self.safe_page_location()
            if await self.wait_for_verified_dashboard(timeout=3):
                self.resume_diagnostics["result"] = "authenticated"
                return True
            # Give saved IdP identity the normal account SSO bootstrap. The
            # widget alone cannot renew an expired account application session.
            # Navigation only: never fill credentials or interact with MFA.
            self.resume_diagnostics["stage"] = "account_sso_bootstrap"
            response = await self.page.goto(self.login_page_url, wait_until="domcontentloaded", timeout=15000)
            self.observe_http_status(response, "bootstrap_http_status")
            try:
                await self.page.wait_for_url(self.is_account_dashboard,
                                             wait_until="domcontentloaded", timeout=10000)
            except Exception:
                self.resume_diagnostics["bootstrap_location"] = self.safe_page_location()
                self.resume_diagnostics["bootstrap_evidence"] = await self.safe_auth_page_evidence()
                self.resume_diagnostics["result"] = "account_authentication_required"
                return False
            self.resume_diagnostics["bootstrap_location"] = self.safe_page_location()
            self.resume_diagnostics["stage"] = "account_energy_redirect"
            await self.page.goto(self.mysmartenergy_redirect, wait_until="domcontentloaded", timeout=20000)
            self.resume_diagnostics["redirect_location"] = self.safe_page_location()
            result = await self.wait_for_verified_dashboard(timeout=7)
            self.resume_diagnostics["result"] = "authenticated" if result else "not_authenticated"
            return result
        except Exception as exc:
            self.resume_diagnostics["exception"] = type(exc).__name__
            self.resume_diagnostics["result"] = "browser_error"
            _LOGGER.info("Saved PSEG session unavailable: stage=%s exception=%s",
                         self.resume_diagnostics["stage"], type(exc).__name__)
            return False

    async def settled_page_content(self):
        """Share bounded document observation; never repeat a navigation/action."""
        from primary_recovery import account_bootstrap_page
        self.transaction.deadline = asyncio.get_running_loop().time() + 10
        def trusted(url):
            target = urlparse(str(url))
            return (self.is_identity_origin(url) or self.is_account_dashboard(url) or
                    account_bootstrap_page(url) or
                    (target.scheme == "https" and target.hostname == "mysmartenergy.psegliny.com"
                     and target.port in (None, 443) and target.username is None
                     and target.path.rstrip("/") == "/Dashboard"))
        async def read():
            remaining = max(1, int((self.transaction.deadline - asyncio.get_running_loop().time()) * 1000))
            await self.page.wait_for_load_state("domcontentloaded", timeout=remaining)
            return await self.page.content()
        return await self.transaction.observe(self.page, read, trusted)

    @staticmethod
    def is_identity_origin(url):
        """Only the HTTPS identity origin may receive factor/OTP actions."""
        try:
            target = urlparse(str(url))
            return (target.scheme == "https"
                    and target.hostname == "id.myaccount.psegliny.com"
                    and target.port in (None, 443) and target.username is None)
        except ValueError:
            return False

    def require_identity_origin(self):
        if not self.is_identity_origin(self.page.url):
            raise RuntimeError("Identity document changed; authentication stopped")

    @staticmethod
    def auth_labels(labels):
        # Exact labels inside authentication forms; never substring contact links.
        return [selector for label in labels for selector in (
            f':is(#okta-sign-in, form) :is(button, a, [role="button"]):text-is("{label}")',
            f':is(#okta-sign-in, form) input[type="submit"][value="{label}"]',
            f':is(#okta-sign-in, form) input[type="button"][value="{label}"]')]

    async def auth_control(self, selectors, frame=None):
        """Every awaited DOM read can cross a navigation boundary."""
        scope = frame or self.page
        for selector in selectors:
            self.require_identity_origin()
            element = await scope.query_selector(selector)
            self.require_identity_origin()
            if element:
                visible = await element.is_visible()
                self.require_identity_origin()
                if visible:
                    return element
        return None

    async def reject_auth_challenge(self):
        if await self.auth_control([
            'iframe[src*="recaptcha"]', 'iframe[src*="hcaptcha"]',
            '[data-sitekey]', 'input[name="captcha"]',
            ':text-is("Verify you are human")', ':text-is("Access Denied")',
            ':text-is("Account locked")',
        ]):
            raise RuntimeError("Unsupported authentication challenge")

    async def click_auth_control(self, element, allow_account_landing=False):
        await self.reject_auth_challenge()
        self.require_identity_origin()
        if not await element.is_visible():
            raise RuntimeError("Authentication control is not visible")
        self.require_identity_origin()
        await element.click()
        if not (allow_account_landing and self.is_account_dashboard(self.page.url)):
            self.require_identity_origin()

    MFA_INPUTS = [
        'input[name="answer"]', 'input[name="verificationCode"]',
        'input[autocomplete="one-time-code"]',
        'input[name="credentials.passcode"]', 'input[name="passcode"]',
    ]

    async def prepare_manual_mfa(self):
        """Recognized visible auth controls only, with at most one send attempt."""
        await self.reject_auth_challenge()
        if self.mfa_method not in {"email", "sms"}:
            return False
        factor_labels = {"email": ["Email"],
                         "sms": ["SMS", "Text", "Text message"]}
        send_labels = {
            "email": ["Receive a code via email", "Email me a code", "Send me an email", "Send code via email"],
            "sms": ["Receive a code via SMS", "Send code via SMS", "Text me a code"],
        }
        factors = self.auth_labels(factor_labels[self.mfa_method])
        sends = self.auth_labels(send_labels[self.mfa_method] + ["Send Code", "Send code"])
        # A code field means delivery may already have happened: never resend.
        if await self.auth_control(self.MFA_INPUTS):
            return True
        factor = await self.auth_control(factors)
        send = await self.auth_control(sends)
        if not factor and not send:
            # Only a recognized authentication method chooser can expand options.
            chooser = await self.auth_control(self.auth_labels([
                "Use a different method", "Try another way", "Choose a different method"]))
            if not chooser:
                return False
            await self.click_auth_control(chooser)
            await asyncio.sleep(2.0)
            self.require_identity_origin()
            await self.reject_auth_challenge()
            factor = await self.auth_control(factors)
            send = await self.auth_control(sends)
        if factor:
            if self._mfa_factor_attempted:
                return False
            self._mfa_factor_attempted = True
            await self.click_auth_control(factor)
            await asyncio.sleep(2.0)
            self.require_identity_origin()
            await self.reject_auth_challenge()
            if await self.auth_control(self.MFA_INPUTS):
                return True
            send = await self.auth_control(sends)
        if not send or self._mfa_send_attempted:
            return False
        # Record before clicking: an uncertain result must never cause a resend.
        self._mfa_send_attempted = True
        await self.click_auth_control(send)
        await asyncio.sleep(3.0)
        self.require_identity_origin()
        await self.reject_auth_challenge()
        return bool(await self.auth_control(self.MFA_INPUTS))

    async def submit_manual_mfa_code(self, code):
        self.require_identity_origin()
        await self.reject_auth_challenge()
        if self._mfa_otp_attempted:
            return False
        # Unknown/cross-origin frames and generic text/tel fields are not OTP UI.
        frame = self.page.main_frame
        field = await frame.wait_for_selector(
            ", ".join(self.MFA_INPUTS), state="visible", timeout=10000)
        self.require_identity_origin()
        if not field:
            return False
        await self.reject_auth_challenge()
        self.require_identity_origin()
        self._mfa_otp_attempted = True
        await field.fill(code)
        self.require_identity_origin()
        verify = await self.auth_control(self.auth_labels(["Verify", "Submit", "Next"]), frame=frame)
        if not verify:
            return False
        await self.click_auth_control(verify, allow_account_landing=True)
        return True

    def log_safe_failure(self, exc):
        # Fixed stage + exception class only. No URL, page, credentials or
        # provider exception text is emitted even at debug level.
        _LOGGER.error("Browser operation failed: stage=%s exception=%s",
                      self.failure_stage, type(exc).__name__)

    async def setup_browser(self) -> bool:
        """Initialize Playwright browser with stealth options."""
        try:
            if self.unattended:
                return await self.setup_ordinary_browser()
            _LOGGER.info("🚀 Initializing Playwright browser...")
            self.playwright = await async_playwright().start()
            
            # Launch browser with stealth options
            self.browser = await self.playwright.chromium.launch(
                headless=self.headless,
                args=[
                    '--no-sandbox',
                    '--disable-blink-features=AutomationControlled',
                    '--disable-dev-shm-usage',
                    '--disable-gpu',
                    '--disable-background-timer-throttling',
                    '--disable-backgrounding-occluded-windows',
                    '--disable-renderer-backgrounding',
                    '--disable-features=TranslateUI',
                    '--disable-ipc-flooding-protection'
                ]
            )
            
            # Create context with stealth options
            state = None if self.fresh else self.load_storage_state()
            self.context = await self.browser.new_context(
                storage_state=state,
                viewport={'width': 1920, 'height': 1080},
                user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
                extra_http_headers={
                    'sec-ch-ua': '"Chromium";v="139", "Not;A=Brand";v="99"',
                    'sec-ch-ua-mobile': '?0',
                    'sec-ch-ua-platform': '"macOS"'
                },
                locale='en-US',
                timezone_id='America/New_York',
                permissions=['geolocation'],
                screen={
                    'width': 1920,
                    'height': 1080
                }
            )
            
            # Create page and apply stealth
            self.page = await self.context.new_page()
            
            # Apply stealth techniques
            await self.page.add_init_script("""
                // Override navigator.webdriver
                Object.defineProperty(navigator, 'webdriver', {
                    get: () => undefined,
                    configurable: true
                });
                
                // Ensure window.chrome exists
                if (!window.chrome) {
                    Object.defineProperty(window, 'chrome', {
                        get: () => ({
                            runtime: {},
                            loadTimes: function() {},
                            csi: function() {},
                            app: {}
                        }),
                        configurable: true
                    });
                }
                
                // Override navigator.permissions
                if (!navigator.permissions) {
                    Object.defineProperty(navigator, 'permissions', {
                        get: () => ({
                            query: function() { return Promise.resolve({ state: 'granted' }); }
                        }),
                        configurable: true
                    });
                }
                
                // Override navigator.plugins
                Object.defineProperty(navigator, 'plugins', {
                    get: () => {
                        const pluginArray = [];
                        const pluginNames = ['Chrome PDF Plugin', 'Chrome PDF Viewer', 'Native Client'];
                        const pluginDescriptions = ['Portable Document Format', 'Portable Document Format', 'Native Client Executable'];
                        const pluginFilenames = ['internal-pdf-viewer', 'mhjfbmdgcfjbbpaeojofohoefgiehjai', 'internal-nacl-plugin'];
                        
                        for (let i = 0; i < pluginNames.length; i++) {
                            const plugin = {
                                name: pluginNames[i],
                                description: pluginDescriptions[i],
                                filename: pluginFilenames[i]
                            };
                            pluginArray[i] = plugin;
                        }
                        
                        Object.defineProperty(pluginArray, 'length', { value: pluginNames.length });
                        return pluginArray;
                    },
                    configurable: true
                });
                
                // Override window dimensions
                Object.defineProperty(window, 'outerWidth', {
                    get: () => 1922,
                    configurable: true
                });
                Object.defineProperty(window, 'outerHeight', {
                    get: () => 1055,
                    configurable: true
                });
                
                // Override deviceMemory
                Object.defineProperty(navigator, 'deviceMemory', {
                    get: () => 8,
                    configurable: true
                });
                
                console.log('🔍 Stealth techniques applied');
            """)
            
            # Set up request interception
            await self.setup_request_interception()
            
            _LOGGER.info("✅ Playwright browser initialized successfully")
            return True
            
        except Exception as e:
            _LOGGER.error("Browser operation failed (details suppressed)")
            return False
    
    async def rearm_after_manual(self):
        """Explicit success only; check fresh protected data before rearming."""
        from recovery_evidence import evidence
        reason, stage, outcome = "operation_error", "protected_data", "unknown"
        try:
            from recovery import RecoveryGate
            if await self.finalize_session():
                stage = "gate_write"
                reason = "gate_write_failed"
                RecoveryGate(self.email).verified()
                reason, outcome = "verified", "verified"
            else:
                reason = getattr(self, "protected_reason", "protected_unavailable")
                outcome = "unknown" if reason == "protected_transport" else "denied"
        except Exception:
            # Cancellation remains propagating; never expose exception messages.
            pass
        self.manual_rearm_diagnostics = evidence("manual_rearm", reason, stage, outcome,
                                                  self.recovery_diagnostics)
        log = _LOGGER.info if outcome == "verified" else _LOGGER.warning
        log("PSEG recovery evidence %s", self.manual_rearm_diagnostics)
        return self.manual_rearm_diagnostics

    async def setup_ordinary_browser(self):
        """Normal browser defaults; only the controller's submit safety guard."""
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=self.headless, args=['--no-sandbox', '--disable-dev-shm-usage'])
        self.context = await self.browser.new_context(
            storage_state=self.load_storage_state(),
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
            locale='en-US', timezone_id='America/New_York')
        self.page = await self.context.new_page()
        return True

    async def setup_request_interception(self):
        """Set up request interception to capture cookies and exceptional dashboard data."""
        try:
            await self.page.route("**/*", self.handle_request)
            _LOGGER.info("✅ Request interception setup complete")
        except Exception as e:
            _LOGGER.warning("Browser operation failed (details suppressed)")
    
    async def handle_request(self, route):
        """Handle intercepted requests to capture cookies and exceptional dashboard data."""
        try:
            request = route.request
            if "mysmartenergy.psegliny.com" in request.url:
                # Capture cookies from MySmartEnergy requests
                if hasattr(request, 'headers') and 'cookie' in request.headers:
                    cookie_header = request.headers['cookie']
                    if cookie_header:
                        # Parse cookies and store them
                        self.parse_cookies(cookie_header)
            elif "exceptionaldashboard" in request.url and request.method == "POST":
                # Capture exceptional dashboard request data
                _LOGGER.info("🔍 Intercepted exceptional dashboard POST request")
                self.exceptional_dashboard_data = {
                    'url': request.url,
                    'method': request.method,
                    'headers': dict(request.headers),
                    'post_data': request.post_data if hasattr(request, 'post_data') else None
                }
                _LOGGER.info(f"📋 Captured exceptional dashboard data")
        except Exception as e:
            _LOGGER.debug("Browser operation failed (details suppressed)")
        
        # Continue with the request
        await route.continue_()
    
    def _log_mfa_error(self, current_url: str):
        """Log clear error when MFA is required."""
        _LOGGER.error("❌ PSEG now requires multi-factor authentication (MFA).")
        _LOGGER.error("   After entering your password, you receive a verification code via email or SMS.")
        _LOGGER.error("   This addon cannot complete MFA automatically.")
        _LOGGER.error("   Complete only the existing pending challenge with its real provider code.")
        _LOGGER.error("   Do not restart sign-in or use a fabricated code to force progress.")
        _LOGGER.error("Verification must be completed explicitly")
    
    def parse_cookies(self, cookie_header: str):
        """Parse cookie header and extract important cookies."""
        try:
            cookies = cookie_header.split(';')
            for cookie in cookies:
                cookie = cookie.strip()
                if '=' in cookie:
                    name, value = cookie.split('=', 1)
                    name = name.strip()
                    value = value.strip()
                    
                    # Store important cookies
                    if name in ['MM_SID', '__RequestVerificationToken', 'ASP.NET_SessionId']:
                        self.login_cookies[name] = value
        except Exception as e:
            _LOGGER.warning("Browser operation failed (details suppressed)")
    
    async def simulate_realistic_browsing(self) -> bool:
        """Simulate realistic browsing pattern to avoid detection."""
        try:
            _LOGGER.info("🌐 Starting realistic browsing pattern...")
            
            # Set page timeout to be more generous for the entire process
            self.page.set_default_timeout(30000)  # 30 seconds instead of 20
            
            # Step 1: Start with Brave search
            _LOGGER.info("🔍 Step 1: Navigating to Brave search...")
            await self.page.goto(self.brave_search_url, wait_until='domcontentloaded')
            await asyncio.sleep(random.uniform(2.0, 3.0))
            
            # Simulate reading search results
            await self.page.mouse.wheel(0, random.randint(200, 500))
            await asyncio.sleep(random.uniform(1.0, 2.0))
            
            _LOGGER.info("✅ Brave search loaded")
            
            # Step 2: Navigate to PSEG main site
            _LOGGER.info("🏠 Step 2: Navigating to PSEG main site...")
            await self.page.goto(self.pseg_main_url, wait_until='domcontentloaded')
            await self.page.wait_for_load_state('domcontentloaded', timeout=10000)
            
            _LOGGER.info("✅ PSEG main site loaded")
            
            # Step 3: Find and click login button
            _LOGGER.info("🔑 Step 3: Looking for login button...")
            login_button = await self.page.wait_for_selector('#login', timeout=10000)
            
            if not login_button:
                _LOGGER.error("❌ Login button not found")
                return False
            
            _LOGGER.info("✅ Login button found, clicking...")
            await login_button.click()
            
            # Wait for login page to load
            try:
                await self.page.wait_for_url(lambda url: "id.myaccount.psegliny.com" in url, wait_until="domcontentloaded", timeout=15000)
                await self.page.wait_for_load_state('domcontentloaded', timeout=10000)
                _LOGGER.info("✅ Login page loaded")
            except Exception as e:
                _LOGGER.warning("Browser operation failed (details suppressed)")
                # Check current URL and continue if we're already on the right page
                current_url = self.page.url
                if "id.myaccount.psegliny.com" in current_url:
                    pass
                else:
                    return False
            
            # Step 4: Fill login form
            _LOGGER.info("📝 Step 4: Filling login form...")
            
            # Wait for form fields
            await self.page.wait_for_selector('input[name="username"], input[type="email"], input[type="text"]', timeout=10000)
            await self.page.wait_for_selector('input[name="password"], input[type="password"]', timeout=10000)
            
            # Find username field
            username_field = await self.page.query_selector('input[name="username"], input[type="email"], input[type="text"]')
            if username_field:
                await username_field.click()
                await username_field.fill(self.email)
                _LOGGER.info("✅ Username entered")
            else:
                _LOGGER.error("❌ Username field not found")
                return False
            
            # Find password field
            password_field = await self.page.query_selector('input[name="password"], input[type="password"]')
            if password_field:
                await password_field.click()
                await password_field.fill(self.password)
                _LOGGER.info("✅ Password entered")
            else:
                _LOGGER.error("❌ Password field not found")
                return False
            
            # Find and click LOG IN button
            _LOGGER.info("🔘 Looking for LOG IN button...")
            login_submit_button = await self.page.wait_for_selector('button[type="submit"]:has-text("LOG IN"), button:has-text("LOG IN")', timeout=10000)
            
            if not login_submit_button:
                _LOGGER.error("❌ LOG IN button not found")
                return False
            
            _LOGGER.info("✅ LOG IN button found, clicking...")
            
            # Click the login button
            self.failure_stage = "credential_submit"
            await login_submit_button.click()
            
            # Wait for page to settle (either dashboard redirect or MFA challenge)
            _LOGGER.info("🔄 Waiting for dashboard or MFA challenge...")
            await asyncio.sleep(3.0)
            
            self.failure_stage = "post_submit_document"
            # The content read may follow a redirect. Never classify the cached URL.
            await self.settled_page_content()
            if self.is_identity_origin(self.page.url):
                self.failure_stage = "mfa_factor_selection"
                if not await self.prepare_manual_mfa():
                    return False
                if self.mfa_code:
                    if not await self.submit_manual_mfa_code(self.mfa_code):
                        return False
                else:
                    return "MFA_REQUIRED"
            elif not self.is_account_dashboard(self.page.url):
                # Unknown destinations are not an invitation to retry credentials.
                return False

            # Wait for dashboard to load
            self.failure_stage = "dashboard_navigation"
            _LOGGER.info("🔄 Waiting for dashboard to load...")
            
            try:
                # Wait for redirect to dashboard
                await self.page.wait_for_url(lambda url: "myaccount.psegliny.com/dashboards" in url, wait_until="domcontentloaded", timeout=25000)
                await self.page.wait_for_load_state('domcontentloaded', timeout=10000)
                _LOGGER.info("✅ Dashboard loaded")
            except Exception as e:
                # Check if we're still on the login/OAuth page (login failed)
                current_url = self.page.url
                if "id.myaccount.psegliny.com/oauth2" in current_url:
                    page_content = await self.settled_page_content()
                    if any(x in page_content.lower() for x in ["verification", "code", "multi-factor", "authenticate"]):
                        self._log_mfa_error(current_url)
                    else:
                        pass
                    return False
                else:
                    return False
            
            # Step 5: Wait for exceptional dashboard to load and manually make redirect request
            _LOGGER.info("⚡ Step 5: Waiting for exceptional dashboard and manually making redirect request...")
            
            # Wait for the exceptional dashboard POST request to complete
            await asyncio.sleep(3.0)  # Give time for the POST request to complete
            
            # Scroll to simulate browsing and wait for content to load
            await self.page.mouse.wheel(0, random.randint(600, 800))
            await asyncio.sleep(random.uniform(1.0, 2.0))
            
            # Add additional wait to ensure page is fully loaded
            try:
                await self.page.wait_for_load_state('domcontentloaded', timeout=10000)
            except Exception as e:
                _LOGGER.warning("Browser operation failed (details suppressed)")
            
            # Check if we captured the exceptional dashboard data
            if not self.exceptional_dashboard_data:
                _LOGGER.warning("⚠️ Exceptional dashboard data not captured, trying direct navigation...")
                await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded')
            else:
                _LOGGER.info("✅ Exceptional dashboard data captured, manually making redirect request...")
                
                # Manually make the redirect request with the captured headers
                try:
                    # Extract the important headers from the exceptional dashboard request
                    headers = self.exceptional_dashboard_data['headers']
                    important_headers = {
                        'accept': headers.get('accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8'),
                        'accept-language': headers.get('accept-language', 'en-US,en;q=0.5'),
                        'referer': headers.get('referer', self.exceptional_dashboard),
                        'sec-fetch-dest': 'document',
                        'sec-fetch-mode': 'navigate',
                        'sec-fetch-site': 'same-origin',
                        'upgrade-insecure-requests': '1'
                    }
                    
                    # Get cookies from context for the request
                    context_cookies = await self.context.cookies()
                    cookie_string = '; '.join([f"{cookie['name']}={cookie['value']}" for cookie in context_cookies if cookie['domain'] in ['.psegliny.com', '.myaccount.psegliny.com']])
                    
                    if cookie_string:
                        important_headers['cookie'] = cookie_string
                    
                    _LOGGER.info(f"🔍 Making manual redirect request to {self.mysmartenergy_redirect}")
                    
                    # Make the redirect request manually
                    response = await self.page.request.get(self.mysmartenergy_redirect, headers=important_headers)
                    
                    if response.status == 302:
                        _LOGGER.info("✅ Redirect response received (302)")
                        # Follow the redirect by getting the final URL
                        final_url = response.headers.get('location')
                        if final_url:
                            _LOGGER.info("Following authenticated redirect")
                            try:
                                await self.page.goto(final_url, wait_until='domcontentloaded', timeout=20000)
                            except Exception as nav_error:
                                _LOGGER.warning("Redirect navigation failed; trying direct navigation")
                                await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
                        else:
                            _LOGGER.warning("⚠️ No location header in redirect, trying direct navigation...")
                            await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
                    else:
                        _LOGGER.warning(f"⚠️ Unexpected response status: {response.status}, trying direct navigation...")
                        await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
                        
                except Exception as e:
                    _LOGGER.warning("Browser operation failed (details suppressed)")
                    await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
            
            # Wait for MySmartEnergy dashboard - use more robust navigation approach
            try:
                # First try to wait for the URL change
                await self.page.wait_for_url(lambda url: "mysmartenergy.psegliny.com/Dashboard" in url, wait_until="domcontentloaded", timeout=20000)
            except Exception as e:
                _LOGGER.warning("Browser operation failed (details suppressed)")
                # Fallback: wait for any navigation to complete and check current URL
                await self.page.wait_for_load_state('domcontentloaded', timeout=20000)
                
                # Check if we're on the right page
                current_url = self.page.url
                if "mysmartenergy.psegliny.com/Dashboard" not in current_url:
                    # Try to navigate directly if we're not on the right page
                    await self.page.goto(self.final_dashboard, wait_until='domcontentloaded', timeout=20000)
            
            
            _LOGGER.info("✅ MySmartEnergy Dashboard loaded")
            
            # Step 6: Get cookies from the final dashboard
            _LOGGER.info("🍪 Step 6: Capturing cookies from final dashboard...")
            
            # Wait a moment for any additional requests to complete
            await asyncio.sleep(3.0)
            
            if not await self.wait_for_verified_dashboard():
                return False

            _LOGGER.info("✅ Realistic browsing pattern completed successfully")
            return True
            
        except Exception as e:
            self.log_safe_failure(e)
            return False
    
    async def continue_after_mfa(self, mfa_code: str) -> Optional[str]:
        """
        Continue login flow after MFA challenge. Call when get_cookies() returns 'MFA_REQUIRED'.
        Browser must still be on the MFA challenge page.
        """
        try:
            self.mfa_failure = "mfa_submission"
            self.failure_stage = "mfa_submission"
            if not await self.submit_manual_mfa_code(mfa_code):
                return None

            await asyncio.sleep(2.0)  # Let form submit
            self.mfa_failure = "mfa_not_completed"
            self.failure_stage = "mfa_dashboard_navigation"
            _LOGGER.info("🔄 Waiting for dashboard after MFA...")
            await self.page.wait_for_url(lambda url: "myaccount.psegliny.com/dashboards" in url, wait_until="domcontentloaded", timeout=25000)
            self.mfa_failure = "post_mfa_navigation"
            self.failure_stage = "post_mfa_navigation"
            await self.page.wait_for_load_state('domcontentloaded', timeout=10000)
            _LOGGER.info("✅ Dashboard loaded after MFA")
            
            # Continue from Step 5 (exceptional dashboard)
            await asyncio.sleep(3.0)
            await self.page.mouse.wheel(0, random.randint(600, 800))
            await asyncio.sleep(random.uniform(1.0, 2.0))
            
            if not self.exceptional_dashboard_data:
                await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded')
            else:
                try:
                    headers = self.exceptional_dashboard_data['headers']
                    important_headers = {
                        'accept': headers.get('accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'),
                        'accept-language': headers.get('accept-language', 'en-US,en;q=0.5'),
                        'referer': headers.get('referer', self.exceptional_dashboard),
                        'sec-fetch-dest': 'document', 'sec-fetch-mode': 'navigate',
                        'sec-fetch-site': 'same-origin', 'upgrade-insecure-requests': '1'
                    }
                    context_cookies = await self.context.cookies()
                    cookie_string = '; '.join([f"{c['name']}={c['value']}" for c in context_cookies if c['domain'] in ['.psegliny.com', '.myaccount.psegliny.com']])
                    if cookie_string:
                        important_headers['cookie'] = cookie_string
                    response = await self.page.request.get(self.mysmartenergy_redirect, headers=important_headers)
                    if response.status == 302:
                        final_url = response.headers.get('location')
                        if final_url:
                            await self.page.goto(final_url, wait_until='domcontentloaded', timeout=20000)
                        else:
                            await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
                    else:
                        await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
                except Exception as e:
                    _LOGGER.warning("Browser operation failed (details suppressed)")
                    await self.page.goto(self.mysmartenergy_redirect, wait_until='domcontentloaded', timeout=20000)
            
            await self.page.wait_for_url(lambda url: "mysmartenergy.psegliny.com/Dashboard" in url, wait_until="domcontentloaded", timeout=20000)
            self.mfa_failure = "post_mfa_readiness"
            if not await self.wait_for_verified_dashboard():
                return None
            self.mfa_failure = None
            return self.format_cookies_for_api()
        except Exception as e:
            self.log_safe_failure(e)
            return None
    
    def format_cookies_for_api(self) -> str:
        """Format cookies in the format expected by the API."""
        try:
            cookie_strings = []
            if 'MM_SID' in self.login_cookies:
                cookie_strings.append(f"MM_SID={self.login_cookies['MM_SID']}")
            if '__RequestVerificationToken' in self.login_cookies:
                cookie_strings.append(f"__RequestVerificationToken={self.login_cookies['__RequestVerificationToken']}")
            
            if cookie_strings:
                result = "; ".join(cookie_strings)
                _LOGGER.info("Authenticated target cookies prepared")
                return result
            else:
                _LOGGER.warning("⚠️ No valid cookies to format for API")
                return ""
                
        except Exception as e:
            _LOGGER.warning("Browser operation failed (details suppressed)")
            return ""
    
    async def get_cookies(self) -> Optional[str]:
        """Get cookies by following the realistic browsing pattern."""
        result = None
        try:
            if not await self.setup_browser():
                _LOGGER.error("❌ Failed to setup browser")
                return None
            
            if not self.fresh and await self.try_saved_session():
                await self.rearm_after_manual()
                return self.format_cookies_for_api()

            # Follow the realistic browsing pattern
            result = await self.simulate_realistic_browsing()
            if result is False:
                _LOGGER.error("❌ Realistic browsing pattern failed")
                return None
            if result == "MFA_REQUIRED":
                # Caller should use continue_after_mfa(code) - do NOT cleanup, keep browser alive
                return "MFA_REQUIRED"
            
            # Rearm only while the explicit manual browser is still open.
            await self.rearm_after_manual()

            # Check if we got the cookies we need
            if self.login_cookies:
                _LOGGER.info("✅ SUCCESS: Got cookies from realistic browsing pattern")

                
                # Format cookies for API use
                return self.format_cookies_for_api()
            else:
                _LOGGER.warning("⚠️ No cookies captured, but browsing completed")
                return ""
                
        except Exception as e:
            _LOGGER.error("Browser operation failed (details suppressed)")
            return None
        finally:
            # Don't cleanup when MFA is required - caller needs the browser for continue_after_mfa()
            if result != "MFA_REQUIRED":
                await self.cleanup()
    
    async def cleanup(self):
        """Clean up browser resources."""
        for resource, method in [(self.browser, "close"), (self.playwright, "stop")]:
            if resource is not None:
                try:
                    await asyncio.wait_for(getattr(resource, method)(), timeout=5)
                except Exception:
                    _LOGGER.warning("Browser cleanup failed (details suppressed)")

# API Endpoints for Home Assistant integration
async def get_pseg_cookies(email: str, password: str) -> Optional[str]:
    """
    Get PSEG cookies for Home Assistant integration.
    
    Args:
        email: PSEG account email/username
        password: PSEG account password
    
    Returns:
        Cookie string in format "MM_SID=value; __RequestVerificationToken=value" or None if failed
    """
    try:
        _LOGGER.info("🚀 Starting PSEG cookie acquisition for Home Assistant...")
        cookie_getter = PSEGAutoLogin(email=email, password=password)
        return await cookie_getter.get_cookies()
    except Exception as e:
        _LOGGER.error("Browser operation failed (details suppressed)")
        return None

def get_pseg_cookies_sync(email: str, password: str) -> Optional[str]:
    """
    Synchronous wrapper for get_pseg_cookies.
    
    Args:
        email: PSEG account email/username
        password: PSEG account password
    
    Returns:
        Cookie string in format "MM_SID=value; __RequestVerificationToken=value" or None if failed
    """
    try:
        return asyncio.run(get_pseg_cookies(email, password))
    except Exception as e:
        _LOGGER.error("Browser operation failed (details suppressed)")
        return None

# Compatibility wrapper for existing integration
async def get_fresh_cookies(username: str, password: str) -> Optional[str]:
    """
    Compatibility wrapper for existing integration.
    This function maintains the same interface as the old implementation.
    
    Args:
        username: PSEG account email/username
        password: PSEG account password
    
    Returns:
        Cookie string in format "MM_SID=value; __RequestVerificationToken=value" or None if failed
    """
    try:
        _LOGGER.info("PSEG login requested")
        return await get_pseg_cookies(username, password)
    except Exception as e:
        _LOGGER.error("Browser operation failed (details suppressed)")
        return None

# Test function for standalone usage
async def main():
    """Test function for standalone usage."""
    import argparse
    
    parser = argparse.ArgumentParser(description='PSEG Long Island Auto Login - Home Assistant Addon')
    parser.add_argument('--email', required=True, help='PSEG account email/username')
    parser.add_argument('--password', required=True, help='PSEG account password')
    parser.add_argument('--mfa-method', choices=['email', 'sms'], default='sms',
                        help='MFA delivery: email (default) or sms')
    parser.add_argument('--headed', action='store_true',
                        help='Run with visible browser (for debugging)')
    
    args = parser.parse_args()
    
    _LOGGER.info("🚀 Starting PSEG Auto Login - Home Assistant Addon")
    _LOGGER.info("🔒 Headless mode: %s", not args.headed)
    _LOGGER.info("📱 MFA method: %s", args.mfa_method)
    
    cookie_getter = PSEGAutoLogin(
        email=args.email,
        password=args.password,
        mfa_method=args.mfa_method,
        headless=not args.headed,
    )
    cookies = await cookie_getter.get_cookies()
    
    if cookies == "MFA_REQUIRED":
        _LOGGER.error("❌ MFA required - PSEG sends a verification code to your email or phone.")
        _LOGGER.error("   Check for the code, then run again with the addon API:")
        _LOGGER.error("   POST /login (triggers email) → POST /login/mfa with code")
        return 1
    elif cookies:
        _LOGGER.info("🎉 SUCCESS: Cookies obtained successfully!")
        _LOGGER.info("Session retained privately; credential output suppressed")
        return 0
    else:
        _LOGGER.error("❌ FAILED: Could not obtain cookies")
        return 1

if __name__ == "__main__":
    exit_code = asyncio.run(main())
    exit(exit_code)
