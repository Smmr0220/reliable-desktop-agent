"""Deliver keyboard actions to the Windows window seen at observation time."""

import ast
from dataclasses import dataclass, field
import time

import pywintypes
import win32api
import win32con
import win32gui
import win32process


# These actions have a single destination. Opening or switching apps intentionally
# transfers the keyboard to a different window and is not handled here.
WINDOW_ACTIONS = {"click", "type", "hotkey", "hold_and_press", "drag_and_drop",
                  "highlight_text_span", "scroll"}
# A 32-character burst lost its tail when a second app took focus immediately
# afterwards. Keep PyAutoGUI's normal inter-call pause and recheck more often.
WRITE_BATCH = 16


def window_id(hwnd):
    if hwnd:
        try:
            return hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]
        except pywintypes.error:
            return None


def foreground():
    return window_id(win32gui.GetForegroundWindow())


def window_at(point):
    child = win32gui.WindowFromPoint(point)
    return window_id(win32gui.GetAncestor(child, win32con.GA_ROOT)) if child else None


def restore(target):
    """Restore the same window once, without clicking again or moving the caret."""
    hwnd, _ = target
    if window_id(hwnd) != target or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        return False
    try:
        win32gui.SetForegroundWindow(hwnd)
    except pywintypes.error:
        return False
    deadline = time.monotonic() + .35
    while foreground() != target and time.monotonic() < deadline:
        time.sleep(.01)
    return foreground() == target


# 记录动作执行的结果、生成反馈
@dataclass
class Delivery:
    target: tuple
    sent: list = field(default_factory=list)
    changes: list = field(default_factory=list)
    stopped: str = ""
    updates: list = field(default_factory=list)
    points: list = field(default_factory=list)

    @property
    def decision(self):
        if self.stopped:
            return "REDECIDE"
        if self.changes or self.updates:
            return "UPDATE"
        return "KEEP"

    def feedback(self):
        if self.decision == "KEEP":
            return ""
        sent = ", ".join(self.sent) or "nothing"
        if self.stopped:
            return (f"Window input interrupted. {self.stopped} Sent: {sent}. "
                    "Inspect the current screenshot and continue only the unfinished work. "
                    "Do not repeat earlier edits without checking their effect.")
        notes = [event["reason"] for event in self.updates]
        if self.changes:
            notes.append("restored the original window")
        return f"{self.decision}. {', '.join(notes)}. Sent: {sent}."


def _parts(calls):
    # Break long writes at boundaries where the destination can be checked again.
    for name, send, args, kwargs in calls:
        if name in ("write", "typewrite") and len(args[0]) > WRITE_BATCH:
            for i in range(0, len(args[0]), WRITE_BATCH):
                yield name, send, [args[0][i:i + WRITE_BATCH]], kwargs
        elif name == "press" and isinstance(args[0], list):
            for key in args[0]:
                yield name, send, [key], kwargs
        else:
            yield name, send, args, kwargs


@dataclass
class WindowFrame:
    active: tuple                   # 当前前台窗口的身份
    layout: list                    # 桌面窗口的位置及覆盖顺序
    controls: object = None         # 当前界面的控件、焦点和截图信息
    workspace: object = None        # 工作区信息

    def observe_controls(self, screenshot, capture, grounding):
        if self.active:
            from desktop_agent.agents.control_input import ControlFrame
            self.controls = ControlFrame(self.active[0], screenshot, capture, grounding)

    @classmethod
    def capture(cls):
        # The click location arrives after grounding. Preserve top-to-bottom
        # window order now, before either model starts reasoning.
        layout = []
        active = foreground()

        def collect(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
                try:
                    rect = win32gui.GetWindowRect(hwnd)
                    layout.append((window_id(hwnd), rect))
                except pywintypes.error:
                    pass  # The window closed during enumeration.

        win32gui.EnumWindows(collect, None)
        return cls(active, layout)

    def contains(self, point):
        if self.controls:
            model = self.controls.grounding
            width, height = model.width, model.height
        else:
            width, height = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
        x, y = point
        return 0 <= x < width and 0 <= y < height

    def open_target(self, name):
        """Send a Windows search query only to the new search window."""
        import psutil
        import pyautogui
        from desktop_agent.utils.windows_text import send_text

        report = Delivery(self.active)
        if not self.active or foreground() != self.active:
            report.stopped = "Window changed before opening Windows Search."
            return report
        pyautogui.hotkey("win", "s")
        report.sent.append("win+s")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            search = foreground()
            if search and search != self.active:
                try:
                    if psutil.Process(search[1]).name().casefold() in (
                            "searchhost.exe", "searchapp.exe", "searchui.exe"):
                        break
                except psutil.Error:
                    pass
            time.sleep(.05)
        else:
            report.stopped = "Windows Search did not take focus. No query sent."
            return report
        report.target = search
        for _, send, args, _ in _parts([("write", send_text, [name], {})]):
            if foreground() != search:
                report.stopped = "Windows Search lost focus during entry."
                return report
            send(*args)
            report.sent.append(f"query ({len(args[0])} characters)")
        time.sleep(1)
        if foreground() != search:
            report.stopped = "Windows Search lost focus before Enter."
            return report
        pyautogui.press("enter")
        report.sent.append("enter")
        return report

    def switch(self, name):
        """Use only the windows that were listed when the Worker chose this action."""
        query = str(name).strip().casefold()
        windows = [r for r in self.workspace.resources.values() if r.kind == "window"]
        matches = [r for r in windows if query in (str(r.window[0]), r.title.casefold())]
        if not matches and query:
            matches = [r for r in windows if query.removesuffix(".exe") ==
                       self.workspace.apps[r.window[1]].casefold().removesuffix(".exe")]
        if not matches and query:
            matches = [r for r in windows if query in r.title.casefold()]
        if len(matches) != 1:
            return Delivery(None, stopped="Choose a unique observed window title or id.")
        item = matches[0]
        report = Delivery(item.window)
        if (window_id(item.window[0]) != item.window
                or win32gui.GetWindowText(item.window[0]).strip() != item.title
                or not restore(item.window) or foreground() != item.window):
            report.stopped = "Could not confirm the requested foreground window."
        else:
            report.sent.append("switch_applications")
        return report

    def target_at(self, point):
        x, y = point
        for target, (left, top, right, bottom) in self.layout:
            if left <= x < right and top <= y < bottom:
                return target

    def deliver(self, calls, before=None):
        """Run rendered primitives once, retaining the exact position on focus loss."""
        target = self.active
        report = Delivery(target)
        held = []
        controls = self.controls
        commands = list(_parts(calls))
        # Reject the whole gesture before holding a key or moving the pointer.
        for name, _, args, _ in commands:
            if name in ("click", "moveTo", "dragTo") and not self.contains(args[:2]):
                report.stopped = f"Point {tuple(args[:2])} outside the observed screen. Locate it again."
                return report
        pointer = None
        try:
            for name, send, args, kwargs in commands:
                creation = self.workspace.before_shortcut(args) if self.workspace and name == "hotkey" else None
                if before:
                    before(name, args)
                if name in ("click", "moveTo", "dragTo"):
                    point = tuple(args[:2])
                    if name == "dragTo":
                        if (pointer != win32gui.GetCursorPos() or self.target_at(point) != target
                                or window_at(pointer) != target):
                            report.stopped = "Drag source or destination changed."
                            break
                    else:
                        target = self.target_at(point)
                    report.target = target
                    pointer = point
                    if name == "click" and controls:
                        point = controls.click_point(point, report)
                        if not point:
                            break
                        if not self.contains(point):
                            report.stopped = f"Updated point {point} outside the observed screen. Locate it again."
                            break
                        args = [*point, *args[2:]]
                    if not target or window_at(point) != target:
                        report.stopped = "Pointer action not sent: the window at the observed point changed."
                        break
                elif name in ("scroll", "vscroll", "hscroll"):
                    if pointer != win32gui.GetCursorPos() or window_at(pointer) != target:
                        report.stopped = "The scroll destination changed."
                        break
                elif name not in ("keyUp", "sleep", "mouseUp"):
                    current = foreground()
                    if not target:
                        report.stopped = f"No observed target window. Stopped before {name}."
                        break
                    if current != target:
                        restored = restore(target)
                        report.changes.append(dict(before=name, actual=current, restored=restored))
                        if not restored:
                            report.stopped = f"Could not restore the target window before {name}."
                            break
                    if controls:
                        if not controls.check_focus(report):
                            break
                        if foreground() != target:
                            report.stopped = f"Window changed before {name}."
                            break
                if self.workspace and self.workspace.review:
                    description = controls.description if controls else None
                    element = getattr(controls, "confirmed_element", None) if name == "click" else None
                    report.stopped = self.workspace.review.gui(target, name, args, kwargs, held, description, element)
                    if report.stopped:
                        break
                    if ((name == "click" and window_at(tuple(args[:2])) != target) or
                            (name in ("press", "hotkey", "write", "typewrite") and foreground() != target)):
                        report.stopped = "Destination changed during action review."
                        break
                send(*args, **kwargs)
                if name in ("click", "moveTo", "dragTo"):
                    report.points.append({"action": name, "point": tuple(args[:2]), "window": target})
                if creation:
                    self.workspace.pending = creation
                if controls and name == "click" and not controls.expected:
                    from desktop_agent.agents.control_input import focused
                    controls.bind(focused())
                if name == "keyDown":
                    held.append(args[0])
                elif name == "keyUp":
                    held.remove(args[0])
                if name in ("write", "typewrite"):
                    report.sent.append(f"text ({len(args[0])} characters)")
                    if foreground() != target:
                        report.stopped = "Focus changed during text delivery. Last text destination uncertain."
                        break
                elif name in ("press", "hotkey"):
                    report.sent.append("+".join(args))
                else:
                    report.sent.append(name)
        finally:
            if held:
                import pyautogui
                for key in reversed(held):
                    pyautogui.keyUp(key)
        return report


def desktop_calls(command):
    """Decode the Windows click/type/key primitives already rendered by OSWorldACI."""
    import pyautogui
    from desktop_agent.utils.windows_text import send_text

    literal = None
    for statement in ast.parse(command).body:
        if isinstance(statement, (ast.Import, ast.Try)):
            continue  # The pyautogui import and clipboard import fallback.
        call = statement.value
        name = call.func.attr
        args = [ast.literal_eval(arg) for arg in call.args]
        kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        if call.func.value.id == "pyperclip" and name == "copy":
            literal = args[0]
        elif name == "hotkey" and args == ["ctrl", "v"] and literal is not None:
            yield "write", send_text, [literal], {}
            literal = None
        elif name == "sleep":
            yield name, time.sleep, args, kwargs
        elif name in ("click", "write", "typewrite", "hotkey", "press", "keyDown", "keyUp",
                      "moveTo", "dragTo", "mouseUp", "scroll", "vscroll", "hscroll"):
            yield name, getattr(pyautogui, name), args, kwargs
        else:
            raise ValueError(f"Unexpected desktop input operation: {name}")
