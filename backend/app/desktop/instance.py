"""One copy of the desktop grader at a time, per Windows user.

Two copies would write the same banks, runs and sample cache, each with its own copy in
memory, so one would undo the other's changes. The running copy holds a lock on a file
in the data folder for as long as it runs; the system lets go of it when the process
ends, however it ends. It also writes where it can be reached: its port and launch
token, in the user's own data folder, readable by programs running as that user (who
can read their Credential Manager too). A second start finds the lock taken, asks the
running copy to come forward, and quits.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

LOCK_NAME = "instance.lock"
INFO_NAME = "instance.json"


class Taken(Exception):
    """Another copy holds the lock."""


class Instance:
    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        self._fh = None

    def acquire(self) -> None:
        """Take the lock, or raise ``Taken``."""
        self.folder.mkdir(parents=True, exist_ok=True)
        fh = open(self.folder / LOCK_NAME, "a+b")
        try:
            _lock(fh)
        except OSError:
            fh.close()
            raise Taken() from None
        self._fh = fh

    def publish(self, port: int, token: str) -> None:
        """Say where this copy can be reached."""
        info = {"pid": os.getpid(), "port": port, "token": token}
        tmp = self.folder / (INFO_NAME + ".tmp")
        tmp.write_text(json.dumps(info), encoding="utf-8")
        os.replace(tmp, self.folder / INFO_NAME)

    def release(self) -> None:
        if self._fh is None:
            return
        (self.folder / INFO_NAME).unlink(missing_ok=True)
        try:
            _unlock(self._fh)
        except OSError:
            pass
        finally:
            self._fh.close()
            self._fh = None


def running(folder: Path | str) -> dict | None:
    """Where the copy that holds the lock can be reached, if it has said so."""
    try:
        info = json.loads((Path(folder) / INFO_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or not isinstance(info.get("port"), int) or not info.get("token"):
        return None
    return info


if os.name == "nt":
    import msvcrt

    def _lock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

else:  # the tests also run elsewhere
    import fcntl

    def _lock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
