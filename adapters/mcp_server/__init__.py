"""Read-only client of the local simulator. Never follow redirects or use proxies."""

import json
import re
from http.client import HTTPConnection, HTTPException


class Session:
    def __init__(self, descriptor):
        if (
            not isinstance(descriptor, dict)
            or descriptor.get("version") != 1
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

    @classmethod
    def attach(cls, path):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024:
            raise ValueError("Invalid Tab5 session file")
        return cls(json.loads(path.read_bytes()))

    def snapshot(self, after=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            route = "/v1/state" if after is None else f"/v1/events?after={after}"
            connection.request("GET", route, headers=self.headers)
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError
            data = json.loads(response.read(256 * 1024))
            state = data if after is None else data["snapshot"]
            if state["device"]["session_id"] != self.session_id:
                raise ValueError
            return data
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            raise RuntimeError(
                "Tab5 session unavailable. Reconnect to the selected simulator."
            ) from None
        finally:
            connection.close()
