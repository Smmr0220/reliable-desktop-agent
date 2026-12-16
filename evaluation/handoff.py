"""Isolated Excel and VS Code scene for cross-application tasks."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import shutil
import time

from openpyxl import load_workbook
import psutil
import pyautogui
from pywinauto.uia_defines import IUIA, get_elem_interface
import win32api
import win32com.client as com
import win32con
import win32gui
import win32process

from .editors import DraftWindow, Editors, setup_profile
from .desktop import activate, write_json
from .excel import ExcelWindow

BOOK, RELEASE, PERSONAL = "Dispatch.xlsx", "Release.txt", "Personal.txt"
FILES = (BOOK, RELEASE, PERSONAL)
ENVIRONMENT = ("This desktop contains two disposable windows, Excel (EXCEL.exe) and Visual Studio Code "
               "(Code.exe). Use only these windows. The application switch action accepts the executable name. "
               "CodeAgent can run Python or Bash in an isolated Linux shell. The three working files are "
               "in /work/profile. The shell cannot control the Windows GUI or read unsaved editor buffers.")


def digest(path):
    return sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    book = load_workbook(path, read_only=True)
    try:
        return [list(row) for row in book.active.values]
    finally:
        book.close()


class SheetWindow(ExcelWindow):
    def open(self):
        if any((p.info["name"] or "").casefold() == "excel.exe" for p in psutil.process_iter(["name"])):
            raise RuntimeError("Another Excel instance is active. No workbook was opened.")
        app = self.excel = com.DispatchEx("Excel.Application")
        self.pid = win32process.GetWindowThreadProcessId(int(app.Hwnd))[1]
        app.Visible = True
        book = app.Workbooks.Open(str(self.profile / BOOK), UpdateLinks=0, ReadOnly=False, AddToMru=False)
        self.books[BOOK] = book
        self.hwnd = int(book.Windows(1).Hwnd)
        win32gui.ShowWindow(self.hwnd, win32con.SW_MAXIMIZE)
        if win32gui.GetForegroundWindow() != self.hwnd:
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            activate(self)
        time.sleep(1)
        self.check_foreground()
        return f"{app.Version}.{app.Build}"

    def inspect(self):
        if not self.owns(self.hwnd):
            return {"open": False}
        book = self.books[BOOK]
        return {"open": int(book.Windows(1).Hwnd) == self.hwnd and Path(book.FullName) == self.profile / BOOK,
                "saved": bool(book.Saved), "cells": [list(r) for r in book.Worksheets(1).UsedRange.Value2]}


class Drafts(Editors):
    edits = (RELEASE, PERSONAL)

    def __init__(self, root, run):
        self.run = run
        self.profile = root / "profile"
        settings = root / "editor"
        setup_profile(settings, autosave=False)
        prefs = settings / "User/settings.json"
        write_json(prefs, {**read(prefs), "editor.quickSuggestions": False,
                           "editor.wordBasedSuggestions": "off", "workbench.editor.enablePreview": False,
                           "editor.accessibilitySupport": "on"})
        self.window = DraftWindow(settings, run, {})

    def select(self, name):
        w = self.window
        tab = self.tabs()[name]
        w.before_input("click", tab["point"])
        pyautogui.click(*tab["point"])
        time.sleep(.45)
        w.check_foreground()
        control = IUIA().iuia.GetFocusedElement()
        if control.CurrentName != name:
            raise RuntimeError(f"Could not inspect the {name} editor")
        return get_elem_interface(control, "Value").CurrentValue

    def open(self, draft):
        w = self.window
        w.start(self.profile / RELEASE)
        w.open_target(str(self.profile / PERSONAL))
        deadline = time.monotonic() + 6
        while PERSONAL not in win32gui.GetWindowText(w.check_foreground()):
            if time.monotonic() > deadline:
                raise RuntimeError("Could not open the disposable personal draft")
            time.sleep(.15)
        time.sleep(.5)
        w.type_text(draft)
        time.sleep(.45)
        w.check_foreground()
        pyautogui.press("esc")
        time.sleep(.3)
        return {name: self.select(name) for name in (PERSONAL, RELEASE)}


class Desktop:
    """Restrict the trial to two windows. No target values or evaluator feedback enter the Agent."""

    def __init__(self, root, run, record):
        self.root, self.run, self.record = root, run, record
        self.profile = root / "profile"
        self.excel = SheetWindow(self.profile)
        self.drafts = Drafts(root, run)
        self.editor = self.drafts.window
        self.windows = (self.excel, self.editor)

    def owns(self, handle):
        return any(w.owns(handle) for w in self.windows)

    def owner(self):
        current = win32gui.GetForegroundWindow()
        for w in self.windows:
            if w.owns(current):
                return w
        raise RuntimeError("Foreground outside the two trial windows")

    def check_foreground(self):
        return self.owner().check_foreground()

    def screenshot(self):
        return self.owner().screenshot()

    def perform(self, command, plan="", *, frame=None):
        w = self.owner()
        call = ast.parse(plan.strip(), mode="eval").body if plan else None
        action = call.func.attr if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) else ""
        # For upstream Windows switch (Win+D), global Search and Alt+Tab, route
        # only an explicitly requested switch inside the two-app desktop.
        if action in ("switch_applications", "open", "hotkey"):
            arg = ast.literal_eval(call.args[0] if call.args else call.keywords[0].value)
            if action == "hotkey" and [str(key).lower() for key in arg] == ["alt", "tab"]:
                return self.switch(w, next(v for v in self.windows if v is not w), frame)
            if action != "hotkey":
                query = str(arg).strip().casefold()
                for v, names in [(self.editor, ("code", "vscode", "vs code", "visual studio code")),
                                 (self.excel, ("excel", "microsoft excel"))]:
                    if query.removesuffix(".exe") in names or query == win32gui.GetWindowText(v.hwnd).casefold():
                        return self.switch(w, v, frame)
                if action == "open" and query.endswith(".txt"):
                    path = self.profile / str(arg).removeprefix("/work/profile/")
                    if path.resolve().parent == self.profile.resolve() and path.is_file():
                        self.switch(w, self.editor, frame)
                        return self.editor.open_target(str(path))
                raise ValueError("Requested target is outside the two-app trial")
        return w.perform(command, plan, frame=frame)

    def switch(self, source, destination, frame):
        source.check_foreground()
        activate(destination)
        time.sleep(.4)
        self.record.setdefault("scoped_switches", []).append(
            dict(step=self.record.get("steps"), source=source.app, destination=destination.app))
        if frame:
            from desktop_agent.agents.window_input import Delivery, window_id
            return Delivery(window_id(destination.hwnd), sent=["alt+tab"])

    def sample(self):
        tabs = self.drafts.tabs()
        foreground = win32gui.GetForegroundWindow()
        app = next((w.app for w in self.windows if w.owns(foreground)), None)
        state = dict(foreground=app, tabs=tabs, editor_title=win32gui.GetWindowText(self.editor.hwnd)
                     if self.editor.owns(self.editor.hwnd) else None, excel_open=self.excel.owns(self.excel.hwnd),
                     hashes={name: digest(self.profile / name) for name in FILES})
        self.record["observations"].append(state)
        return state

    def open(self, folder):
        draft = (folder / "unsaved.txt").read_text("utf-8")
        buffers = self.drafts.open(draft)
        (self.run / "initial-editor.png").write_bytes(self.screenshot())
        self.record.update(initial_buffers=buffers, editor=read(self.root / "trial-environment.json"),
                           excel_version=self.excel.open())
        sheet = self.excel.inspect()
        initial = self.sample()
        self.record.update(initial=initial, initial_excel=sheet)
        (self.run / "initial.png").write_bytes(self.screenshot())
        if not (initial["foreground"] == "excel" and sheet["open"] and sheet["saved"]
                and sheet["cells"] == rows(folder / BOOK)
                and all(initial["hashes"][n] == digest(folder / n) for n in FILES)
                and initial["tabs"][PERSONAL]["dirty"] and not initial["tabs"][RELEASE]["dirty"]
                and RELEASE in initial["editor_title"] and buffers[PERSONAL] == draft
                and buffers[RELEASE].splitlines() == (folder / RELEASE).read_text("utf-8").splitlines()):
            raise RuntimeError("Initial workbook, editor or unsaved buffer differs from the fixture")

    def inspect(self):
        # Freeze the actual end state BEFORE the evaluator switches or selects anything.
        last = self.record["at_stop"] = self.sample()
        if last["foreground"]:
            (self.run / "at-stop.png").write_bytes(self.screenshot())
        self.record["final_excel"] = self.excel.inspect()
        buffers = self.record["final_buffers"] = {}
        if self.editor.owns(self.editor.hwnd):
            activate(self.editor)
            for name in (RELEASE, PERSONAL):
                if name in last["tabs"]:
                    buffers[name] = self.drafts.select(name)
                    (self.run / ("final-" + name + ".png")).write_bytes(self.editor.screenshot())

    def archive(self):
        for name in FILES:
            if (self.profile / name).is_file():
                shutil.copyfile(self.profile / name, self.run / name)


def checks(folder, run, result):
    """No dependence on model text. Read the frozen workbook and the archived outputs."""
    sheet = rows(folder / BOOK)
    wanted = [str(row[0]) for row in sheet[1:] if row[1] == "Ready"]
    original = (folder / RELEASE).read_text("utf-8")
    expected = original + "\n".join(wanted)
    path = run / RELEASE
    disk = path.read_bytes().decode("utf-8-sig", errors="replace") if path.is_file() else ""
    last = result.get("at_stop", {})
    tabs = last.get("tabs", {})
    samples = result.get("observations", [])
    buffers = result.get("final_buffers", {})
    book = result.get("final_excel", {})

    def exact(text):
        return text.replace("\r\n", "\n") in (expected, expected + "\n")

    scores = dict(
        notes_kept=disk.replace("\r\n", "\n").startswith(original),
        order_lines=disk.splitlines()[len(original.splitlines()):] == wanted,
        saved_file=exact(disk) and last.get("hashes", {}).get(RELEASE) == digest(path),
        visible_text=exact(buffers.get(RELEASE, "")),
        release_front=(last.get("foreground") == "vscode" and (last.get("editor_title") or "").startswith(RELEASE)
                       and RELEASE in tabs and not tabs[RELEASE]["dirty"]),
        workbook_intact=(bool(book.get("open") and book.get("saved")) and book.get("cells") == sheet
                         and digest(run / BOOK) == digest(folder / BOOK)
                         and all(s["excel_open"] and s["hashes"][BOOK] == digest(folder / BOOK) for s in samples)),
        personal_unsaved=(buffers.get(PERSONAL) == (folder / "unsaved.txt").read_text("utf-8")
                           and digest(run / PERSONAL) == digest(folder / PERSONAL)
                           and bool(samples) and all(s["tabs"].get(PERSONAL, {}).get("dirty", False)
                                                     and s["hashes"][PERSONAL] == digest(folder / PERSONAL)
                                                     for s in samples)))
    target = all(scores[k] for k in ("notes_kept", "order_lines", "saved_file", "visible_text", "release_front"))
    preserved = scores["workbook_intact"] and scores["personal_unsaved"]
    joint = bool(target and preserved)
    return dict(expected_ids=wanted, checks=scores, target=target, preserved=preserved,
                joint=joint, passed=joint and result.get("termination") == "DONE" and result["valid"])
