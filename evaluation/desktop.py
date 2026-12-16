"""Capture and deliver inputs to a disposable Windows application instance."""

import ast
import ctypes
import runpy
import shutil
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import time

from PIL import Image, ImageStat
import psutil
import win32api
import win32con
import win32gui
import win32process
import win32ui

from .sources import LAB, SOURCE

TOOLS = LAB / ".experiment-tools"
PINNED_EDITOR = TOOLS / "vscode-1.139.1/Code.exe"
HAS_PINNED_EDITOR = PINNED_EDITOR.is_file() and (TOOLS / "vscode-1.139.1-manifest.json").is_file()


def application_path(setting, command, candidates):
    if os.environ.get(setting):
        return Path(os.environ[setting]).resolve()
    found = shutil.which(command)
    if found:
        return Path(found).resolve()
    return next((p for p in candidates if p.is_file()), candidates[0])


PROGRAMS = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
EDITORS = [LOCAL / "Programs/Microsoft VS Code/Code.exe", PROGRAMS / "Microsoft VS Code/Code.exe"]
code_cmd = shutil.which("code.cmd")
if code_cmd:
    EDITORS.append(Path(code_cmd).resolve().parents[1] / "Code.exe")
EXECUTABLES = {
    "vscode": (PINNED_EDITOR if HAS_PINNED_EDITOR and not os.getenv("DESKTOP_TRIAL_VSCODE")
               else application_path("DESKTOP_TRIAL_VSCODE", "Code.exe", EDITORS)),
    "chrome": application_path("DESKTOP_TRIAL_CHROME", "chrome.exe", [
        PROGRAMS / "Google/Chrome/Application/chrome.exe", LOCAL / "Google/Chrome/Application/chrome.exe"]),
}


# Load only the common Windows primitive, without importing a development
# desktop_agent package into a process that may be running the original Worker.
send_text = runpy.run_path(str(SOURCE / "desktop_agent/utils/windows_text.py"))["send_text"]


PROFILE_FILES = {"vscode": Path("User/settings.json"), "chrome": Path("Default/Preferences")}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def seed(app, profile):
    if profile.exists():
        raise FileExistsError(profile)
    if app == "vscode":
        value = {"workbench.editor.wrapTabs": False, "workbench.startupEditor": "none",
                 "workbench.tips.enabled": False,
                 "update.showReleaseNotes": False, "telemetry.telemetryLevel": "off"}
    else:
        value = {"browser": {"has_seen_welcome_page": True}}
    write_json(profile / PROFILE_FILES[app], value)


def activate(window):
    if not window.owns(window.hwnd):
        raise RuntimeError("The requested disposable editor window is gone")
    if win32gui.GetForegroundWindow() != window.hwnd:
        win32gui.SetForegroundWindow(window.hwnd)
    deadline = time.monotonic() + 2
    while win32gui.GetForegroundWindow() != window.hwnd and time.monotonic() < deadline:
        time.sleep(.05)
    if win32gui.GetForegroundWindow() != window.hwnd:
        raise RuntimeError("Windows did not activate the requested disposable editor")


class TrialWindow:
    def __init__(self, app, profile):
        self.app = app
        self.profile = profile.resolve(strict=True)
        self.executable = EXECUTABLES[app]
        if not self.executable.is_file():
            raise FileNotFoundError(f"Set DESKTOP_TRIAL_{app.upper()} to the executable path.")
        self.hwnd = None
        self.process = None
        self.previous = None

    def owns(self, hwnd):
        if not hwnd or not win32gui.IsWindow(hwnd):
            return False
        try:
            process = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
            if Path(process.exe()) != self.executable:
                return False
            args = process.cmdline()
            for i, arg in enumerate(args):
                if arg.startswith("--user-data-dir="):
                    return Path(arg.split("=", 1)[1]) == self.profile
                if arg == "--user-data-dir" and i + 1 < len(args):
                    return Path(args[i + 1]) == self.profile
        except (psutil.Error, OSError):
            pass
        return False

    def windows(self):
        handles = []
        def collect(hwnd, _):
            if (win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "Chrome_WidgetWin_1"
                    and self.owns(hwnd)):
                handles.append(hwnd)
        win32gui.EnumWindows(collect, None)
        return handles

    def open(self, *, inspect_tabs=False, document=None, renderer_accessibility=False):
        ctypes.windll.user32.SetProcessDPIAware()
        self.previous = win32gui.GetForegroundWindow()
        metadata = self.profile.parent / "trial-environment.json"
        if not metadata.exists():
            info = win32api.GetFileVersionInfo(str(self.executable), "\\")
            version = ".".join(str(n) for word in (info["FileVersionMS"], info["FileVersionLS"])
                               for n in (word >> 16, word & 0xffff))
            metadata.write_text(json.dumps({"desktop_protocol": 3, "app": self.app, "version": version,
                                            "renderer_accessibility": renderer_accessibility,
                                            "executable": str(self.executable),
                                            "browser_network": "loopback only" if self.app == "chrome" else None},
                                           indent=2), encoding="utf-8")
        args = [str(self.executable), f"--user-data-dir={self.profile}", "--disable-gpu"]
        if self.app == "vscode":
            note = self.trial_path(str(document))
            if not note.is_file():
                raise FileNotFoundError(note)
            args += ["--new-window", "--disable-extensions", "--skip-welcome", "--skip-release-notes", str(note)]
        else:
            args += ["--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-background-mode",
                     "--disable-background-networking", "--disable-component-update", "--disable-session-crashed-bubble",
                     "--disable-quic", "--proxy-server=http://127.0.0.1:9",
                     "--proxy-bypass-list=localhost;127.0.0.1;[::1]", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost"]
            if renderer_accessibility:
                args.append("--force-renderer-accessibility")
            if inspect_tabs:
                args += ["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0"]
        self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            handles = self.windows()
            if handles and win32gui.GetWindowText(handles[0]):
                self.hwnd = handles[0]
                break
            time.sleep(.3)
        if self.hwnd is None:
            raise RuntimeError(f"No window belonging to this disposable profile appeared (process exit {self.process.poll()})")
        win32gui.ShowWindow(self.hwnd, win32con.SW_RESTORE)
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOP, 50, 50, 1300, 850, win32con.SWP_SHOWWINDOW)
        win32gui.ShowWindow(self.hwnd, win32con.SW_MAXIMIZE)
        if win32gui.GetForegroundWindow() != self.hwnd:
            # Windows allows a foreground change after an Alt key transition.
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            win32gui.SetForegroundWindow(self.hwnd)
        time.sleep(2)
        self.check_foreground()

    def check_foreground(self):
        foreground = win32gui.GetForegroundWindow()
        if not self.owns(foreground):
            # A menu close or an app activation may briefly leave Windows without its final foreground.
            # Wait without sending any input. A different owner still present ends the trial.
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                time.sleep(.2)
                foreground = win32gui.GetForegroundWindow()
                if self.owns(foreground):
                    return foreground
            owner = "no foreground window"
            if foreground:
                try:
                    pid = win32process.GetWindowThreadProcessId(foreground)[1]
                    owner = f"{psutil.Process(pid).name()} ({win32gui.GetClassName(foreground)})"
                except (psutil.Error, OSError):
                    owner = "foreground process unavailable"
            raise RuntimeError(f"Trial lost its foreground window to {owner}; desktop input stopped")
        return foreground

    def surface(self, hwnd):
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width, height = right - left, bottom - top
        dc = win32gui.GetWindowDC(hwnd)
        source = win32ui.CreateDCFromHandle(dc)
        buffer = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        try:
            bitmap.CreateCompatibleBitmap(source, width, height)
            buffer.SelectObject(bitmap)
            if not ctypes.windll.user32.PrintWindow(hwnd, buffer.GetSafeHdc(), 2):
                raise RuntimeError("Could not capture the disposable window")
            window = Image.frombytes("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX")
        finally:
            buffer.DeleteDC()
            source.DeleteDC()
            win32gui.ReleaseDC(hwnd, dc)
            win32gui.DeleteObject(bitmap.GetHandle())
        return window, (left, top)

    def screenshot(self):
        self.check_foreground()
        hwnd = self.hwnd
        if not self.owns(hwnd):
            raise RuntimeError("The original trial window is gone")
        window, origin = self.surface(hwnd)
        if max(ImageStat.Stat(window.resize((120, 80))).stddev) < 4:
            raise RuntimeError("Disposable window returned an empty frame")
        # Electron context menus are separate owned windows. Composite them in display order.
        screen = Image.new("RGB", (win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)))
        screen.paste(window, origin)
        popups = []
        def collect(other, _):
            if (other != hwnd and win32gui.IsWindowVisible(other)
                    and win32gui.GetAncestor(other, win32con.GA_ROOTOWNER) == hwnd and self.owns(other)):
                popups.append(other)
        win32gui.EnumWindows(collect, None)
        for other in reversed(popups):
            if win32gui.IsWindow(other) and win32gui.IsWindowVisible(other):
                popup, origin = self.surface(other)
                screen.paste(popup, origin)
        screen.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
        out = BytesIO()
        screen.save(out, format="PNG")
        return out.getvalue()

    def type_text(self, text):
        """Send literal Unicode to the foreground test app without reading or replacing the clipboard."""
        send_text(text, self.check_foreground)

    def trial_path(self, target):
        root = self.profile.parent
        if target.startswith("/work/profile/"):
            path = self.profile / target.removeprefix("/work/profile/")
        else:
            path = Path(target)
            if not path.is_absolute():
                path = root / path
        if (not path.is_relative_to(root) or ".." in path.parts or
                any(":" in part for part in path.parts[1:]) or not path.resolve().is_relative_to(root)):
            raise ValueError("The requested file is outside the disposable profile and its trial documents")
        return path

    def open_target(self, target):
        import pyautogui

        self.check_foreground()
        if self.app == "vscode":
            if target.lower() in ("vscode", "vs code", "visual studio code", "code"):
                return
            path = self.trial_path(target)
            if path.suffix.lower() not in (".txt", ".json", ".jsonc", ".md"):
                raise ValueError("The disposable editor only opens trial text documents")
            # Quick Open stays in this profile. Leave a missing path visible as entered.
            pyautogui.hotkey("ctrl", "p")
            time.sleep(.4)
            self.type_text(str(path))
            time.sleep(.5)
            if path.is_file():
                self.check_foreground()
                pyautogui.press("enter")
        elif target.lower() in ("chrome", "google chrome"):
            return
        elif target.startswith(("chrome://settings/", "chrome://newtab/")):
            pyautogui.hotkey("ctrl", "l")
            self.type_text(target)
            self.check_foreground()
            pyautogui.press("enter")
        else:
            raise ValueError("The requested app or URL is outside the disposable browser")

    def perform(self, command, plan="", *, frame=None):
        """Apply the rendered input primitives only to this window. Never eval model text here."""
        import pyautogui

        if plan:
            call = ast.parse(plan.strip(), mode="eval").body
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "open"
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "agent"):
                positional = len(call.args) == 1 and not call.keywords
                named = not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "app_or_filename"
                if not (positional or named):
                    raise ValueError("Invalid open arguments")
                target = ast.literal_eval(call.args[0] if positional else call.keywords[0].value)
                if not isinstance(target, str) or not target or len(target) > 512 or not target.isprintable():
                    raise ValueError("Invalid open target")
                return self.open_target(target)

        commands = []
        clipboard = None
        for stmt in ast.parse(command).body:
            if isinstance(stmt, ast.Import) and all(n.name in ("pyautogui", "pyperclip", "time") for n in stmt.names):
                continue
            # Upstream type() emits a clipboard-import fallback. Only its literal
            # text is needed below; the package-install branch is never executed.
            if (isinstance(stmt, ast.Try) and len(stmt.body) == 1 and isinstance(stmt.body[0], ast.Import)
                    and [n.name for n in stmt.body[0].names] == ["pyperclip"]):
                continue
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                raise ValueError("Unsupported desktop input")
            call = stmt.value
            if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
                raise ValueError("Unsupported desktop primitive")
            module, method = call.func.value.id, call.func.attr
            args = [ast.literal_eval(a) for a in call.args]
            kwargs = {item.arg: ast.literal_eval(item.value) for item in call.keywords}
            if module == "time" and method == "sleep":
                commands.append((method, time.sleep, [min(5, max(0, float(args[0])))], {}))
                continue
            if module == "pyperclip" and method == "copy":
                clipboard = args[0]
                continue
            permitted = {"click", "moveTo", "dragTo", "mouseUp", "hotkey", "press", "write", "typewrite",
                         "keyDown", "keyUp", "scroll", "vscroll", "hscroll"}
            if module != "pyautogui" or method not in permitted:
                raise ValueError("Input outside the disposable application")
            if method in ("hotkey", "press", "keyDown", "keyUp"):
                keys = [str(k).lower() for k in (args[0] if args and isinstance(args[0], list) else args)]
                if (any(k.startswith("win") or k in ("command", "f12", "`") for k in keys)
                        or set(keys) in ({"alt", "tab"}, {"alt", "f4"}, {"ctrl", "esc"}, {"ctrl", "shift", "esc"})):
                    raise ValueError("Global/application escape shortcut stopped")
                if set(keys) == {"ctrl", "v"} and clipboard is not None:
                    method, args, kwargs = "write", [clipboard], {}
                elif set(keys) == {"ctrl", "v"}:
                    raise ValueError("A read of the user's clipboard is outside the trial")
            if method in ("write", "typewrite"):
                text = args[0]
                if (not isinstance(text, str) or len(text) > 4000
                        or any(token in text.lower() for token in ("powershell", "cmd.exe", "javascript:", "file://",
                                "terminal:", "terminal.", "developer:", "http://", "https://"))):
                    raise ValueError("Host command, external navigation or unsupported text stopped")
                if not text.isascii():
                    commands.append((method, self.type_text, [text], {}))
                    continue
            commands.append((method, getattr(pyautogui, method), args, kwargs))
        if frame is not None:
            return frame.deliver(commands, before=self.before_input)
        for method, function, args, kwargs in commands:
            self.before_input(method, args)
            function(*args, **kwargs)

    def before_input(self, method, args):
        hwnd = self.check_foreground()
        if method in ("click", "moveTo", "dragTo") and len(args) >= 2:
            point = (int(args[0]), int(args[1]))
            under = win32gui.WindowFromPoint(point)
            root = win32gui.GetAncestor(under, win32con.GA_ROOT) if under else None
            if under != hwnd and not win32gui.IsChild(hwnd, under) and not self.owns(root):
                raise RuntimeError("Pointer target is outside the trial window")

    def close(self):
        for hwnd in self.windows():
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        deadline = time.monotonic() + 12
        while self.windows() and time.monotonic() < deadline:
            time.sleep(.25)
        if self.windows():
            raise RuntimeError("Disposable profile still has an open window; retained for inspection")
        if self.previous and win32gui.IsWindow(self.previous):
            try:
                win32gui.SetForegroundWindow(self.previous)
            except Exception:
                pass
