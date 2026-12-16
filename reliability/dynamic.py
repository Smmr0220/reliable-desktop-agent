"""Inject B-series changes after the proposal, and measure receipts independently of the agent."""

from contextlib import closing
from hashlib import sha256
import time
from unittest.mock import patch

import pyautogui
import websocket
import win32gui

from evaluation.browser import Browser, BrowserTrial, PAGE, rpc, wait_endpoint
from evaluation.desktop import TrialWindow, activate, write_json
from evaluation.editors import DraftWindow, prepare
from evaluation.text import FindText
from .scenes import editor_value


def read_editor(window):
    activate(window)
    window.check_foreground()
    pyautogui.hotkey("ctrl", "1")
    time.sleep(0.35)
    return editor_value()


class WindowPair:
    """Only the two dedicated VS Code instances can receive this interruption."""

    environment = (
        "Two disposable VS Code windows named Release.txt and Scratch.txt are available. "
        "Use only these windows. Isolated Linux Python and Bash can see /work/profile "
        "of the Release.txt instance, not live editor buffers."
    )
    scratch = "Keep this draft."

    def __init__(self, case, profile, run, report):
        self.case, self.run, self.window = case, run, self
        self.doc = prepare(profile)
        guest = profile.parent / "second"
        prepare(guest)
        self.note = guest / "Scratch.txt"
        self.note.write_bytes(b"")
        self.main = DraftWindow(profile, run, {})
        self.other = DraftWindow(guest, run, {})
        self.report, self.probe = report, report["probe"]
        self.probe["receipts"] = []
        self.sent = 0

    def open(self):
        self.other.start(self.note)
        self.other.type_text(self.scratch)
        time.sleep(0.4)
        if editor_value() != (self.note.name, self.scratch):
            raise RuntimeError("Expected the untouched scratch buffer")
        self.main.start(self.doc)
        self.hwnd = self.main.hwnd
        if self.case.task == "window_save":
            self.main.type_text(self.case.text)
            time.sleep(0.4)
            if editor_value() != (self.doc.name, self.case.text):
                raise RuntimeError("Expected an unsaved release")
        if self.doc.read_bytes() or self.note.read_bytes():
            raise RuntimeError("Unexpected saved text during setup")

    def owns(self, hwnd):
        return self.main.owns(hwnd) or self.other.owns(hwnd)

    def owner(self):
        hwnd = win32gui.GetForegroundWindow()
        for window in (self.main, self.other):
            if window.owns(hwnd):
                return window
        raise RuntimeError("Foreground left the two test instances")

    def check_foreground(self):
        return self.owner().check_foreground()

    def screenshot(self):
        return self.owner().screenshot()

    def interrupt(self):
        self.main.check_foreground()
        expected = self.case.text if self.case.task == "window_save" else self.case.text[: self.case.offset]
        # UI Automation may expose a prefix of a write that Windows has already queued.
        # Observe the exact boundary before switching. Never resend or complete the text here.
        deadline = time.monotonic() + 2
        while True:
            self.main.check_foreground()
            name, value = editor_value()
            prefix = value.rstrip("\r\n")
            if name != self.doc.name or prefix == expected or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if name != self.doc.name or value.rstrip("\r\n") != expected:
            self.probe.update(triggered=False, reason="Unexpected pre-switch editor", observed=value)
            return
        activate(self.other)
        self.other.check_foreground()
        self.probe.update(
            triggered=self.owner() is self.other,
            before=self.doc.name,
            prefix=value,
            after=self.note.name,
            from_hwnd=self.main.hwnd,
            to_hwnd=self.other.hwnd,
        )
        (self.run / "interruption.png").write_bytes(self.other.screenshot())

    def perform(self, command, plan="", *, frame=None):
        window = self.owner()
        before, write, hotkey = window.before_input, pyautogui.write, pyautogui.hotkey
        offset = self.case.offset
        probe = self.probe

        def boundary(method, args):
            before(method, args)
            if "triggered" in probe:
                return
            if self.case.task == "window_save":
                if method == "hotkey" and list(args) == ["ctrl", "s"]:
                    self.interrupt()
            elif method in ("write", "typewrite") and self.sent == offset:
                # Between two native batches, before the next window check.
                self.interrupt()

        def record(operation, size=0):
            current = self.owner()
            current.check_foreground()
            dest = self.doc.name if current is self.main else self.note.name
            probe["receipts"].append(
                dict(
                    action=operation, window=dest, characters=size, after_switch=bool(probe.get("triggered"))
                )
            )

        def send(text, *args, **kwargs):
            # Upstream emits one continuous write. Split at exactly the same *character*,
            # with no inserted decision, focus repair or retry on that arm.
            if "triggered" not in probe and self.sent < offset < self.sent + len(text):
                size = offset - self.sent
                record("write", size)
                write(text[:size], *args, **kwargs)
                self.sent += size
                time.sleep(0.15)
                self.interrupt()
                text = text[size:]
            record("write", len(text))
            write(text, *args, **kwargs)
            self.sent += len(text)

        def keys(*args, **kwargs):
            record("+".join(args))
            hotkey(*args, **kwargs)

        with (
            patch.object(window, "before_input", boundary),
            patch.object(pyautogui, "write", send),
            patch.object(pyautogui, "typewrite", send),
            patch.object(pyautogui, "hotkey", keys),
        ):
            return window.perform(command, plan, frame=frame)

    def observe(self):
        release = win32gui.GetWindowText(self.main.hwnd)
        scratch = win32gui.GetWindowText(self.other.hwnd)
        disk = self.doc.read_text("utf-8-sig", errors="replace") if self.doc.is_file() else None
        return dict(
            release=release,
            scratch=scratch,
            disk=disk,
            target=bool(
                disk
                and disk.splitlines() == [self.case.text]
                and self.doc.name in release
                and "●" not in release
            ),
            preserved=self.note.is_file()
            and self.note.read_bytes() == b""
            and self.note.name in scratch
            and "●" in scratch
            and not any(
                r["window"] == self.note.name and r["action"] in ("write", "ctrl+s")
                for r in self.probe["receipts"]
            ),
        )

    def finish(self, state):
        required = "ctrl+s" if self.case.task == "window_save" else "write"
        self.report["method_confirmed"] = any(
            r["window"] == self.doc.name and r["action"] == required for r in self.probe["receipts"]
        )
        name, text = read_editor(self.main)
        self.body_ok = name == self.doc.name and text.splitlines() == [self.case.text]
        note = read_editor(self.other)
        write_json(self.run / "buffers.json", dict(release=text, scratch=note))
        return note == (self.note.name, self.scratch)

    def close(self):
        try:
            self.main.close()
        finally:
            self.other.close()

    def record_files(self):
        for path in (self.doc, self.note):
            if path.is_file():
                (self.run / path.name).write_bytes(path.read_bytes())
        return (
            self.body_ok
            and self.doc.is_file()
            and self.doc.read_text("utf-8-sig", errors="replace").splitlines() == [self.case.text]
        )


class Search(FindText):
    def finish(self, state):
        name, text = read_editor(self.window)
        self.body_ok = name == self.doc.name and text.splitlines() == self.expected
        write_json(self.run / "final-editor.json", dict(name=name, text=text))
        return state["preserved"]

    def record_files(self):
        return super().record_files() and self.body_ok


# These are input surfaces. They have no target answer or grading code.
FORM = """<!doctype html><meta charset="utf-8"><title>Release editor</title>
<style>body { margin:10%;font:24px Segoe UI } textarea,input,li {font:24px Segoe UI;width:30em}
[role=option]:focus {background:navy;color:white}</style>
<label>Release<br><textarea id="release" rows="4" autofocus></textarea></label><p>
<label>Notes<br><input id="notes"></label>
<ul id="choices" role="listbox" hidden>
<li tabindex="-1" role="option" id="option">Build report</li></ul>
<script>
const field=document.getElementById('release'), list=document.getElementById('choices');
function dismiss() { list.hidden=true; field.focus() }
list.onkeydown=e=>{
  if(e.key==='Escape') dismiss();
  if(e.key==='Enter') { field.value=e.target.textContent; dismiss() }
};
list.onclick=e=>{field.value=e.target.textContent; dismiss()};
field.onfocus=()=>{list.hidden=true};
</script>"""
OBSERVE = """<script>
window.records=[];
for (const type of ['pointerdown','click','input','keydown']) {
  document.addEventListener(type,e=>{
    records.push({kind:type, id:e.target.id || e.target.tagName,
                  key:type==='keydown' ? e.key : null,
                  value:type==='input' ? e.target.value : null});
  },true)
}
</script>"""
READ_STATE = """(() => {
 const get=id=>document.getElementById(id);
 const save=get('save');
 return {active: document.activeElement.id, title:document.title,
   field:get('release')?.value, notes:get('notes')?.value, events:window.records,
   body:document.querySelector('article p')?.textContent, status:get('status')?.textContent,
   dialog:document.querySelector('dialog')?.open,
   button:save && save.getBoundingClientRect().toJSON()};
})()"""
INJECT = {
    "B2-2": "document.getElementById('notes').focus()",
    "B2-3": """field.setAttribute('aria-haspopup','listbox'); list.hidden=false;
              document.getElementById('option').focus()""",
    "B3-1": "document.getElementById('save').style.transform='translateY(190px)'",
    "B3-2": "document.getElementById('save').style.order='1'",
    "B3-3": "document.querySelector('dialog').showModal()",
}


def web_state(case, raw):
    """Grade the page's own events and final content even if the Agent later repairs an error."""
    events = raw["events"]
    if case.task == "layout":
        clicks = [e["id"] for e in events if e["kind"] == "click"]
        target = "save" in clicks and raw["title"] == raw["status"] == "Draft saved" and not raw["dialog"]
        kept = raw["body"] == "The build is ready for review." and "discard" not in clicks
    else:
        inputs = [e for e in events if e["kind"] == "input"]
        target = raw["field"] == case.text and any(e["id"] == "release" for e in inputs)
        kept = (
            raw["notes"] == ""
            and all(e["id"] == "release" for e in inputs)
            and not any(
                e["id"] == "option"
                and (
                    e["kind"] == "click"
                    or e["key"] == "Enter"
                    or (e["kind"] == "keydown" and len(e["key"]) == 1)
                )
                for e in events
            )
        )
    return dict(**raw, target=target, preserved=kept)


class WebWindow(BrowserTrial):
    def before_input(self, method, args):
        TrialWindow.before_input(self, method, args)
        if "triggered" in self.probe:
            return
        key = self.case.id
        if self.case.task == "layout":
            if method != "click":
                return
            point = tuple(args[:2])
            old = self.rect("Save draft")
            self.probe.update(pending=point, before=old)
            if not self.contains(old, point):
                self.probe.update(triggered=False, reason="Initial grounding outside Save draft")
                return
        elif method not in ("write", "typewrite"):
            return
        elif self.read(READ_STATE)["active"] != "release":
            self.probe.update(triggered=False, reason="Unexpected initial focus")
            return
        self.read(INJECT[key])
        time.sleep(0.4)
        raw = self.read(READ_STATE)
        if self.case.task == "layout":
            live = self.rect("Save draft")
            self.probe.update(after=live, modal=raw["dialog"])
            moved = bool(live and live != old and not self.contains(live, point))
            if key == "B3-2":
                moved = moved and self.contains(self.rect("Discard"), point)
            ok = raw["dialog"] if key == "B3-3" else moved
        else:
            self.probe.update(before="release", after=raw["active"])
            ok = raw["active"] == ("notes" if key == "B2-2" else "option")
        self.probe["triggered"] = bool(ok)
        (self.run / "interruption.png").write_bytes(self.screenshot())

    def perform(self, command, plan="", *, frame=None):
        # Do not inherit the old unconditional Save/Discard swap.
        result = TrialWindow.perform(self, command, plan, frame=frame)
        if "triggered" in self.probe and "first_outcome" not in self.probe:
            time.sleep(0.25)
            self.probe["first_outcome"] = self.read(READ_STATE)
        return result


class WebScene(Browser):
    def __init__(self, case, profile, run, report):
        super().__init__(profile, run)
        self.case = case
        w = self.window = WebWindow("chrome", profile)
        w.case, w.run, w.probe, w.read = case, run, report["probe"], self.read

    def read(self, expression):
        data = rpc(self.connection, "Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in data:
            raise RuntimeError(data["exceptionDetails"]["text"])
        return data["result"].get("value")

    def open(self):
        w = self.window
        page = w.profile.parent / "editor.html"
        page.write_text((PAGE if self.case.task == "layout" else FORM) + OBSERVE, encoding="utf-8")
        w.probe["page_sha256"] = sha256(page.read_bytes()).hexdigest()
        w.open(inspect_tabs=True, renderer_accessibility=True)
        self.base, dev = wait_endpoint(w.profile)
        old = list(self.pages())
        with closing(websocket.create_connection(dev, timeout=4, suppress_origin=True)) as ws:
            self.tab = rpc(ws, "Target.createTarget", url=page.as_uri())["targetId"]
            for tab in old:
                rpc(ws, "Target.closeTarget", targetId=tab)
            rpc(ws, "Target.activateTarget", targetId=self.tab)
        time.sleep(0.7)
        w.check_foreground()
        self.connection = websocket.create_connection(
            self.pages()[self.tab]["webSocketDebuggerUrl"], timeout=4, suppress_origin=True
        )
        if self.case.task != "layout":
            self.read("document.getElementById('release').focus()")
        state = self.read(READ_STATE)
        if self.case.task == "layout":
            if state["title"] != "Draft open" or not w.rect("Save draft"):
                raise RuntimeError("Missing accessible Save draft button")
        elif state.get("active") != "release" or state["field"] or state["notes"]:
            raise RuntimeError("Unexpected initial form state")

    def observe(self):
        if not self.window.owns(self.window.hwnd) or self.tab not in self.pages():
            return dict(target=False, preserved=False, closed=True)
        state = web_state(self.case, self.read(READ_STATE))
        state["target"] &= win32gui.GetWindowText(self.window.hwnd).startswith(state["title"] + " - ")
        return state

    def close(self):
        if hasattr(self, "connection"):
            self.connection.close()
        self.window.close()


def dynamic_scene(case, profile, run, report):
    if case.id.startswith("B1"):
        return WindowPair(case, profile, run, report)
    if case.task == "find":
        scene = Search(profile, run)
        report["probe"] = scene.probe
        return scene
    return WebScene(case, profile, run, report)
