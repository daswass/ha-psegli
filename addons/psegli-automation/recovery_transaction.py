"""One operation's navigation observations and verified session finalization.
No credential retries, breaker rearming, challenge interactions or extra owners.
"""
import asyncio
from dataclasses import dataclass, field
from uuid import uuid4


@dataclass
class RecoveryTransaction:
    diagnostics: dict
    deadline: float
    operation_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self):
        self.diagnostics.update(operation_id=self.operation_id, protected_verified=False,
                                storage_persisted=False, submission_uncertain=False)

    def phase(self, value):
        self.diagnostics['stage'] = value

    def reserve_submission(self):
        # The endpoint's durable gate is already reserved. This is the local
        # irreversible boundary, set BEFORE the normal UI action can begin.
        self.diagnostics['submission_uncertain'] = True

    async def observe(self, page, read, trusted):
        """Reacquire only a read invalidated by an actual document replacement.

        Unknown errors, ambiguous controls, closed pages and unchanged documents
        propagate. This never repeats fill/click/navigation or extends deadline.
        """
        while True:
            before = page.url
            if not trusted(before):
                raise ValueError('Untrusted recovery observation')
            changed = asyncio.Event()
            def navigated(frame):
                if frame is page.main_frame:
                    changed.set()
            watching = hasattr(page, 'main_frame') and callable(getattr(page, 'on', None))
            if watching:
                page.on('framenavigated', navigated)
            try:
                try:
                    return await read()
                except Exception as exc:
                    known = (type(exc).__module__.startswith('playwright.') and
                             any(x in str(exc).lower() for x in (
                                 'execution context was destroyed', 'interrupted by another navigation')))
                    remaining = self.deadline - asyncio.get_running_loop().time()
                    if (not known or (hasattr(page, 'is_closed') and page.is_closed()) or remaining <= 0):
                        raise
                    if watching and not changed.is_set():
                        try:
                            await asyncio.wait_for(changed.wait(), timeout=remaining)
                        except asyncio.TimeoutError:
                            raise exc
                    elif not watching and page.url == before:
                        raise
                    if (hasattr(page, 'is_closed') and page.is_closed()) or not trusted(page.url):
                        raise
            finally:
                if watching:
                    page.remove_listener('framenavigated', navigated)
            await asyncio.sleep(0)


async def finalize_verified_session(browser, verify, capture):
    """Verify first, then capture/persist exactly the post-verification snapshot."""
    # A failed later verification must never leave an earlier cookie string
    # available for an endpoint to return as this transaction's handoff.
    browser.login_cookies = {}
    browser.target_cookies = []
    diagnostics = getattr(browser, 'recovery_diagnostics', None)
    if isinstance(diagnostics, dict):
        diagnostics.update(protected_verified=False, storage_persisted=False)
    complete = False
    try:
        if not await verify():
            return False
        if isinstance(diagnostics, dict):
            diagnostics['protected_verified'] = True
        if not await capture():
            return False
        if isinstance(diagnostics, dict):
            diagnostics['storage_persisted'] = True
        complete = True
        return True
    finally:
        if not complete:
            browser.login_cookies = {}
            browser.target_cookies = []
