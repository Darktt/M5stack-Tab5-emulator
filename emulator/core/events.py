"""Bounded, in-memory change log. The runtime lock protects snapshots and cursors."""

from collections import deque
from threading import Condition
from time import time


class Events:
    def __init__(self, lock, state):
        self.changed = Condition(lock)
        self.state = state
        self.history = deque(maxlen=128)
        self.sequence = 0
        self.code_revision = 0

    def publish(self, kind, source, *, run_id=None, **data):
        # Only structured telemetry goes here, never editor contents or logs.
        with self.changed:
            self.sequence += 1
            self.history.append(
                {
                    "seq": self.sequence,
                    "time": time(),
                    "source": source,
                    "type": kind,
                    "session_id": self.state.session_id,
                    "device_id": "tab5-0",
                    "run_id": run_id if run_id is not None else self.state.run_id,
                    "state_revision": self.state.revision,
                    "code_revision": self.code_revision,
                    "data": data,
                }
            )
            self.changed.notify_all()

    def read(self, after, snapshot, timeout=0):
        with self.changed:
            if timeout and not self.changed.wait_for(
                lambda: self.sequence != after, timeout
            ):
                return None
            # A new subscriber or an invalid/expired cursor starts from a complete snapshot.
            reset = (
                after is None
                or after < self.sequence - len(self.history)
                or after > self.sequence
            )
            return {
                "reset": reset,
                "cursor": self.sequence,
                "events": []
                if reset
                else [event for event in self.history if event["seq"] > after],
                "snapshot": snapshot(),
            }
