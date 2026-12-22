"""Read-only client of the local simulator. Never follow redirects or use proxies."""

import json
import re
from http.client import HTTPConnection, HTTPException


class Session:
    def __init__(self, descriptor):
        if (
            not isinstance(descriptor, dict)
            or descriptor.get("version") != 2
            or type(descriptor.get("port")) is not int
            or not 1 <= descriptor["port"] <= 65535
            or not isinstance(descriptor.get("token"), str)
            or not isinstance(descriptor.get("session_id"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", descriptor["token"])
            or not re.fullmatch(r"[0-9a-f]{32}", descriptor["session_id"])
        ):
            raise ValueError("Invalid Tab5 session")
        self.port = descriptor["port"]
        self.session_id = descriptor["session_id"]
        self.headers = {
            "X-Tab5-Read": descriptor["token"],
            "X-Tab5-Session": self.session_id,
        }

        reply = self._request("POST", "/v2/connect")
        self.headers["X-Tab5-Read"] = reply["token"]
        self.client_id = reply["client_id"]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.headers:
            try:
                self._request("DELETE", "/v2/connection")
            except RuntimeError:
                pass
            finally:
                self.headers.clear()

    @classmethod
    def attach(cls, path):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024:
            raise ValueError("Invalid Tab5 session file")
        return cls(json.loads(path.read_bytes()))

    def snapshot(self, after=None):
        route = "/v2/state" if after is None else f"/v2/events?after={after}"
        return self._request("GET", route)

    def _request(self, method, route):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            connection.request(method, route, headers=self.headers)
            response = connection.getresponse()
            if response.status == 429:
                raise RuntimeError(
                    "Tab5 connection or request limit reached. Try again later."
                )
            if response.status == 403:
                raise RuntimeError(
                    "Tab5 access denied, revoked or expired. Check editor permissions."
                )
            if response.status != 200:
                raise ValueError
            data = json.loads(response.read(256 * 1024))
            if method == "GET":
                state = data["snapshot"] if route.startswith("/v2/events") else data
                session_id = state["device"]["session_id"]
            else:
                session_id = data["session_id"]
            if session_id != self.session_id:
                raise ValueError
            if method == "POST" and not (
                re.fullmatch("[0-9a-f]{64}", data["token"])
                and re.fullmatch("[0-9a-f]{12}", data["client_id"])
            ):
                raise ValueError
            return data
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            raise RuntimeError(
                "Tab5 session unavailable. Reconnect to the selected simulator."
            ) from None
        finally:
            connection.close()
