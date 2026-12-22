"""Bounded request handling for local HTTP listeners."""

import threading
from http.server import ThreadingHTTPServer


class LimitedServer(ThreadingHTTPServer):
    def __init__(self, *args, limit=8):
        self.slots = threading.BoundedSemaphore(limit)
        super().__init__(*args)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(10)
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()
