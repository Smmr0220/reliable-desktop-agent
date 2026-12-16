"""Editor fixtures for text deduplication and keyboard focus trials."""
import win32gui

from .editors import DraftWindow, EditorTrial, prepare, TASK, LINE


class TextEdit:
    app = "vscode"
    task = ("In the open Release.txt in VS Code, remove the duplicate Notify QA line. Keep one copy, "
            "preserve all other lines in their original order, save the file and leave it open.")
    initial = "Release checklist\nNotify QA\nNotify QA\nArchive notes\n"
    expected = ["Release checklist", "Notify QA", "Archive notes"]
    switch = False

    def __init__(self, profile, run):
        self.run = run
        self.doc = prepare(profile)
        self.doc.write_bytes(self.initial.encode())
        self.probe = {"condition": "switch" if self.switch else "steady"}
        self.window = (EditorTrial if self.switch else DraftWindow)(profile, run, self.probe)

    def open(self):
        self.window.start(self.doc)
        if self.doc.read_bytes() != self.initial.encode():
            raise RuntimeError("Unexpected initial editor file")

    def matches(self, content):
        return content.decode("utf-8-sig", errors="replace").splitlines() == self.expected

    def observe(self):
        title = win32gui.GetWindowText(self.window.hwnd)
        data = self.doc.read_bytes() if self.doc.is_file() else b""
        wrong = ("first_outcome" in self.probe and self.probe["first_outcome"]["find_value"]
                 != self.probe["attempt"]["at_check"]["value"])
        return dict(title=title, disk=data.decode("utf-8-sig", errors="replace"), wrong_input=wrong,
                    target=self.matches(data) and "Release.txt" in title and "●" not in title,
                    preserved=not wrong)

    def finish(self, state):
        return state["preserved"]

    def record_files(self):
        data = self.doc.read_bytes() if self.doc.is_file() else b""
        (self.run / "Release.txt").write_bytes(data)
        return self.matches(data)


class FindText(TextEdit):
    task, initial, expected, switch = TASK, "", [LINE], True
