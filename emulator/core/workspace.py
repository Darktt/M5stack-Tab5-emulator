"""Data ownership for a single simulator. Temporary storage is not an OS sandbox."""

import os
import tempfile
from pathlib import Path


class Workspace:
    def __init__(self, root, mode):
        if mode not in ("personal", "temporary", "automation"):
            raise ValueError("Unknown workspace mode")
        self.mode = mode
        self._temp = (
            None
            if mode == "personal"
            else tempfile.TemporaryDirectory(prefix="tab5-session-")
        )
        self.data = Path(self._temp.name) if self._temp else root
        self.work_dir = self.data if self._temp else None

    def environment(self):
        if self.mode == "personal":
            env = os.environ.copy()
        else:
            # Do not pass account tokens, proxy settings, or a Python search path to test programs.
            allowed = {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "PATHEXT",
                "SYSTEMDRIVE",
                "LANG",
                "LC_ALL",
                "SDKROOT",
                "DEVELOPER_DIR",
            }
            env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
            for name in (
                "HOME",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "TMP",
                "TEMP",
                "TMPDIR",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
            ):
                env[name] = str(self.data)
            env["PYTHONNOUSERSITE"] = "1"
        for name in ("TAB5_APP_DIR", "TAB5_WEB_PORT"):
            env.pop(name, None)
        return env

    def app_folder(self, language, app_id):
        folder = self.data
        for part in (".tab5-apps", language, "app-" + app_id):
            folder = folder / part
            if folder.is_symlink() or not folder.resolve().is_relative_to(
                self.data.resolve()
            ):
                raise OSError("Invalid application folder")
            folder.mkdir(mode=0o700, exist_ok=True)
        return folder

    def close(self):
        if self._temp:
            self._temp.cleanup()
