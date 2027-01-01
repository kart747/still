"""File locks between timetrack's own processes, on Linux and Windows."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def _try(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _wait(fd: int) -> None:
        while not _try(fd):
            time.sleep(0.05)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _wait(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def held(path: Path):
    """Wait for the lock, hold it, let go."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        _wait(f.fileno())
        try:
            yield
        finally:
            _unlock(f.fileno())


_held = []                                               # open for as long as the process lives


class Running:
    """Says "this background program is running" for as long as the process lives.

    The lock goes away with the process however it ends, so a leftover pid file is never believed.
    """

    def __init__(self, folder: Path, name: str):
        self.lock, self.pid_file = folder / f"{name}.running", folder / f"{name}.pid"

    def claim(self) -> bool:
        """False if another one is running."""
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.lock, "a")                         # noqa: SIM115 (kept open until the process ends)
        if not _try(f.fileno()):
            f.close()
            return False
        _held.append(f)
        self.pid_file.write_text(str(os.getpid()), encoding="utf-8")
        return True

    def pid(self) -> int | None:
        """The running process, None if there is none."""
        if not self.lock.exists():
            return None
        with open(self.lock, "a") as f:
            if _try(f.fileno()):
                _unlock(f.fileno())
                return None
        try:
            return int(self.pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
