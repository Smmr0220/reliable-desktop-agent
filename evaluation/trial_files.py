"""Windows sharing locks for evaluator inputs and prior experimental records."""

from contextlib import ExitStack, contextmanager
from pathlib import Path

import pywintypes
import win32con
import win32file
import winerror


def open_for_read(path, sharing):
    return win32file.CreateFile(str(path), win32con.GENERIC_READ, sharing, None,
                                win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)


@contextmanager
def deny_evaluator_reads(paths):
    """Keep every listed file unreadable during the actor's lifetime."""
    with ExitStack() as stack:
        targets = sorted({Path(path).resolve(strict=True) for path in paths})
        for path in targets:
            handle = open_for_read(path, 0)
            stack.callback(handle.Close)
            try:
                probe = open_for_read(path, win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE
                                      | win32con.FILE_SHARE_DELETE)
            except pywintypes.error as error:
                if error.winerror != winerror.ERROR_SHARING_VIOLATION:
                    raise
            else:
                probe.Close()
                raise RuntimeError(f"Evaluator file is still readable: {path}")
        yield len(targets)
