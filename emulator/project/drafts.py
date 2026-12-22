"""One versioned draft for the two languages, scoped to a running editor service."""

import json
import os
import tempfile
from pathlib import Path


class Drafts:
    def __init__(self, path, events):
        self.path = path
        self.events = events

    def read(self):
        with self.events.changed:
            return (
                self.events.code_revision,
                self.path.read_bytes() if self.path.is_file() else b"",
            )

    def save(self, x):
        if not (
            isinstance(x, dict)
            and type(x.get("base")) is int
            and x["base"] >= 0
            and type(x.get("index")) is int
            and x["index"] in (0, 1)
            and all(
                isinstance(x.get(k), list)
                and len(x[k]) == 2
                and all(isinstance(v, str) for v in x[k])
                for k in ("names", "code")
            )
        ):
            raise ValueError
        raw = json.dumps(
            {k: x[k] for k in ("index", "names", "code")}, ensure_ascii=False
        ).encode()
        with self.events.changed:
            revision, current = self.read()
            # Repeating a successful request after losing its reply is harmless.
            if current == raw:
                return True, revision
            if revision != x["base"]:
                return False, revision
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=self.path.parent, delete=False
                ) as f:
                    tmp = Path(f.name)
                    f.write(raw)
                os.replace(tmp, self.path)
            finally:
                if tmp:
                    tmp.unlink(missing_ok=True)
            self.events.code_revision += 1
            self.events.publish("editor.changed", "editor")
            return True, self.events.code_revision
