"""Per-connection read grants. There is deliberately no execution scope."""

import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass
class Grant:
    client_id: str
    expires: float
    events: bool = True
    window: float = 0
    count: int = 0


class Access:
    MAX_CLIENTS = 4
    TTL = 3600
    REQUESTS_PER_SECOND = 30

    def __init__(self, session_id, clock=time.monotonic):
        self.session_id = session_id
        self.clock = clock
        self.lock = threading.RLock()
        self.invitation = secrets.token_hex(32)
        self.clients = {}
        self.audit = deque(maxlen=32)
        self.publish = None

    def _record(self, action, grant=None):
        self.audit.append(
            {
                "time": int(time.time()),
                "action": action,
                "client_id": grant.client_id if grant else None,
            }
        )

    def _expire(self):
        now = self.clock()
        for token, grant in list(self.clients.items()):
            if grant.expires <= now:
                del self.clients[token]
                self._record("expired", grant)

    def connect(self, secret):
        with self.lock:
            if not self.invitation or not secrets.compare_digest(
                self.invitation.encode(), secret.encode()
            ):
                raise PermissionError
            self._expire()
            if len(self.clients) >= self.MAX_CLIENTS:
                raise OverflowError
            token = secrets.token_hex(32)
            client = Grant(secrets.token_hex(6), self.clock() + self.TTL)
            self.clients[token] = client
            self._record("connected", client)
            return {
                "session_id": self.session_id,
                "client_id": client.client_id,
                "token": token,
            }

    def authorize(self, token, action):
        with self.lock:
            self._expire()
            grant = self.clients.get(token)
            if not grant:
                raise PermissionError
            if action == "disconnect":
                del self.clients[token]
                self._record("disconnected", grant)
                return
            if action not in ("state", "events") or (
                action == "events" and not grant.events
            ):
                raise PermissionError
            now = self.clock()
            if now - grant.window >= 1:
                grant.window = now
                grant.count = 0
            if grant.count >= self.REQUESTS_PER_SECOND:
                raise OverflowError
            grant.count += 1
            return grant

    def manage(self, action="list", client_id=None):
        # Called only through the authenticated editor listener.
        with self.lock:
            self._expire()
            if action in ("revoke", "enable_events", "disable_events"):
                for token, g in self.clients.items():
                    if g.client_id == client_id:
                        break
                else:
                    raise KeyError("Client has disconnected")
                if action == "revoke":
                    del self.clients[token]
                    self.invitation = None
                else:
                    g.events = action == "enable_events"
                self._record(action, g)
            elif action == "revoke_all":
                self.invitation = None
                self.clients.clear()
                self._record(action)
            elif action == "resume":
                if self.invitation is None:
                    invitation = secrets.token_hex(32)
                    self.publish(invitation)
                    self.invitation = invitation
                    self._record(action)
            elif action != "list":
                raise ValueError
            return {
                "accepting": bool(self.invitation),
                "max_clients": self.MAX_CLIENTS,
                "clients": [
                    {
                        "client_id": g.client_id,
                        "events": g.events,
                        "remaining": max(0, int(g.expires - self.clock())),
                    }
                    for g in self.clients.values()
                ],
                "audit": list(self.audit),
            }
