"""Durable, fail-closed permission for one unattended primary login attempt."""
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path


class RecoveryGate:
    """Global API lock serializes access; disk commit precedes any browser work.

    A missing record permits the opt-in first attempt. Any ambiguous existing
    record denies it. No automatic retry after failure, cancellation or restart.
    """
    def __init__(self, username, root=Path("/data/recovery"), clock=time.time):
        self.root = Path(root)
        self.path = self.root / (hashlib.sha256(username.strip().lower().encode()).hexdigest() + ".json")
        self.clock = clock

    def read(self):
        if self.root.is_symlink() or self.path.is_symlink():
            raise ValueError("Unsafe recovery storage")
        if not self.path.exists():
            return {"version": 1, "state": "ready", "not_before": 0}
        if self.path.stat().st_mode & 0o077:
            raise ValueError("Recovery state permissions invalid")
        record = json.loads(self.path.read_text())
        if (not isinstance(record, dict) or record.get("version") != 1
                or record.get("state") not in {"ready", "manual_required"}
                or type(record.get("not_before")) not in (int, float)
                or not 0 <= record["not_before"] < float("inf")):
            raise ValueError("Recovery state invalid")
        return record

    def write(self, state, not_before=0):
        if self.root.is_symlink() or self.path.is_symlink():
            raise ValueError("Unsafe recovery storage")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        fd, temporary = tempfile.mkstemp(prefix=".recovery-", dir=self.root)
        try:
            with os.fdopen(fd, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump({"version": 1, "state": state, "not_before": not_before}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            directory = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def reserve(self):
        try:
            record = self.read()
            if record["state"] != "ready" or self.clock() < record["not_before"]:
                return False
            # Persist BEFORE navigation/credential submission. An uncertain HTTP
            # response or a killed app cannot cause another automatic submission.
            self.write("manual_required")
            return True
        except (OSError, ValueError, TypeError):
            return False

    def verified(self):
        # Only protected-data verified automatic or explicit manual success may
        # rearm. Even successful recovery cannot repeatedly submit every poll.
        self.write("ready", self.clock() + 1800)
