"""Task-owned serialization for session transactions and recorder imports."""
import asyncio


class SessionLock:
    """Allow nested service helpers in the owning task, never other tasks.

    All integration session access (including persistence) uses this lock.
    Client executor wrappers must drain cancelled work before releasing it.
    """

    def __init__(self):
        self._lock = asyncio.Lock()
        self._owner = None
        self._depth = 0

    async def __aenter__(self):
        task = asyncio.current_task()
        if self._owner is not task:
            await self._lock.acquire()
            self._owner = task
        self._depth += 1
        return self

    async def __aexit__(self, *exc):
        self._depth -= 1
        if not self._depth:
            self._owner = None
            self._lock.release()


async def async_session_job(function, *args):
    """Keep session ownership until executor work actually stops, even on cancel.

    Cancelling an asyncio future cannot stop a running requests call. Shield
    and drain it without blocking HA's event loop or starting another request.
    """
    future = asyncio.get_running_loop().run_in_executor(None, function, *args)
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(future)
            break
        except asyncio.CancelledError:
            if future.cancelled():
                raise
            cancelled = True
        except Exception:
            if cancelled:
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result
