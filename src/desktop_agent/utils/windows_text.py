"""Direct Windows text delivery shared by the CLI and the disposable desktop."""
import ctypes
import time
from ctypes import wintypes


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("key", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _InputValue(ctypes.Union):
    _fields_ = [("keyboard", _KeyboardInput), ("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("value", _InputValue)]


def send_text(text, check=None):
    # Slice by Python character so an emoji's surrogate pair stays in one SendInput.
    for start in range(0, len(text), 16):
        if check:
            check()
        encoded = text[start:start + 16].encode("utf-16-le")
        events = []
        for i in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[i:i + 2], "little")
            for flags in (0x0004, 0x0006):
                events.append(_Input(1, _InputValue(keyboard=_KeyboardInput(0, unit, flags, 0, 0))))
        if ctypes.windll.user32.SendInput(len(events), (_Input * len(events))(*events),
                                          ctypes.sizeof(_Input)) != len(events):
            raise OSError("Windows did not deliver the complete text")
        # Match the inter-action pause of PyAutoGUI.write. SendInput queues
        # keystrokes before the editor has necessarily processed the whole batch.
        time.sleep(.1)
