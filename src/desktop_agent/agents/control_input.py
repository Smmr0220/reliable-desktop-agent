"""Match a pending desktop action to its live control and restore keyboard focus."""

from dataclasses import dataclass
from io import BytesIO
import time

from comtypes import COMError
from PIL import Image, ImageChops
import pyautogui
from pywinauto.uia_defines import IUIA
from pywinauto.uia_element_info import UIAElementInfo
import win32gui


UI_ERRORS = (COMError, ValueError)


def focused():
    try:
        return IUIA().iuia.GetFocusedElement()
    except UI_ERRORS:
        return None


def identity(element):
    if element:
        try:
            return tuple(element.GetRuntimeId())
        except UI_ERRORS:
            return None


def bounds(rect):
    return rect.left, rect.top, rect.right, rect.bottom


@dataclass
class Control:
    element: object
    runtime_id: tuple
    kind: int
    name: str
    rect: tuple

    def contains(self, point):
        left, top, right, bottom = self.rect
        return left <= point[0] < right and top <= point[1] < bottom

    def live_point(self, old, *, confirm=None):
        """Require the original, enabled element to be visible at the new point."""
        e = self.element
        try:
            if (identity(e) != self.runtime_id or e.CurrentControlType != self.kind or
                    e.CurrentName != self.name or not e.CurrentIsEnabled or e.CurrentIsOffscreen):
                return None
            left, top, right, bottom = rect = bounds(e.CurrentBoundingRectangle)
            point = old if rect == self.rect else ((left + right) // 2, (top + bottom) // 2)
            hit = UIAElementInfo.from_point(*point).element
            # Some accessibility providers return a document whose own bounds
            # exclude the point. Do not use that hit to identify a tab or action.
            if hit and confirm and rect == self.rect:
                l, t, r, b = bounds(hit.CurrentBoundingRectangle)
                if r > l and b > t and not (l <= point[0] < r and t <= point[1] < b):
                    return point if confirm(self, point, (l, t, r, b)) else None
            # A button can expose a descendant label at its center.
            while hit:
                if identity(hit) == self.runtime_id:
                    return point
                hit = IUIA().iuia.ControlViewWalker.GetParentElement(hit)
        except UI_ERRORS:
            return None


def visible_controls(hwnd):
    """Cache geometry before model inference, while retaining live element references."""
    ui, ids = IUIA().iuia, IUIA().UIA_dll
    request = ui.CreateCacheRequest()
    for key in ("RuntimeId", "ControlType", "Name", "BoundingRectangle", "IsOffscreen"):
        request.AddProperty(getattr(ids, f"UIA_{key}PropertyId"))
    interactive = {IUIA().known_control_types[k] for k in
                   ("Edit", "Button", "CheckBox", "RadioButton", "ComboBox", "Hyperlink", "TabItem", "ListItem")}
    condition = ui.CreatePropertyCondition(ids.UIA_IsKeyboardFocusablePropertyId, True)
    controls = []
    try:
        items = ui.ElementFromHandle(hwnd).FindAllBuildCache(ids.TreeScope_Descendants, condition, request)
        for i in range(items.Length):
            item = items.GetElement(i)
            if item.CachedControlType not in interactive or item.CachedIsOffscreen:
                continue
            rect = bounds(item.CachedBoundingRectangle)
            if rect[2] > rect[0] and rect[3] > rect[1]:
                controls.append(Control(item, tuple(item.GetCachedPropertyValue(ids.UIA_RuntimeIdPropertyId)),
                                        item.CachedControlType, item.CachedName, rect))
    except UI_ERRORS:
        return []
    return sorted(controls, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]))


def patch_at(screen, point, size, margin=0):
    """Use the same physical-to-observation mapping as the grounding agent."""
    with Image.open(BytesIO(screen)) as image:
        x, y = (round(p * n / physical) for p, n, physical in zip(point, image.size, size))
        return image.crop((x - 64 - margin, y - 30 - margin, x + 64 + margin, y + 30 + margin)).convert("RGB")


def difference(first, second):
    diff = ImageChops.difference(first, second).convert("L").histogram()
    return sum(diff[32:]) / sum(diff)


def match_near(target, screen, prediction, size):
    # The model can pick a slightly different spot within the same label.
    # Align the old patch locally, then verify that location again before clicking.
    radius = 12
    area = patch_at(screen, prediction, size, radius)
    w, h = target.size
    score, dx, dy = min(
        (difference(target, area.crop((x, y, x + w, y + h))), x - radius, y - radius)
        for y in range(2 * radius + 1) for x in range(2 * radius + 1)
    )
    if score < .035:
        with Image.open(BytesIO(screen)) as image:
            return tuple(round((round(p * n / physical) + delta) * physical / n)
                         for p, delta, n, physical in zip(prediction, (dx, dy), image.size, size))


def suggestion_in_editor(edit, active):
    """A completion list can own focus inside the target editor."""
    ids = IUIA().UIA_dll
    if (not active or edit.CurrentControlType != ids.UIA_EditControlTypeId
            or "haspopup=" not in (edit.CurrentAriaProperties or "")):
        return False
    parent = IUIA().iuia.ControlViewWalker.GetParentElement
    choices = parent(active)
    if not choices or choices.CurrentControlType != ids.UIA_ListControlTypeId:
        return False
    editor = identity(parent(edit))
    return editor is not None and identity(parent(choices)) == editor


class ControlFrame:
    def __init__(self, hwnd, screen, capture, grounding):
        self.screen, self.capture, self.grounding = screen, capture, grounding
        self.hwnd = hwnd
        self.description = None
        self.confirmed_element = None
        self.controls = visible_controls(hwnd)
        self.bind(focused())

    def bind(self, element):
        self.element = element
        self.expected = identity(element)

    def click_point(self, point, report):
        """Reuse the same control, re-ground a moved visual target, or request a new decision."""
        self.confirmed_element = None

        def confirm(original, xy, hit_rect):
            # Require agreement from a fresh control scan and two local images.
            current = next((c for c in visible_controls(self.hwnd) if c.contains(xy)), None)
            if (not current or current.runtime_id != original.runtime_id or current.name != original.name
                    or current.kind != original.kind or current.rect != original.rect):
                return False
            size = self.grounding.width, self.grounding.height
            delta = difference(patch_at(self.screen, xy, size), patch_at(self.capture(), xy, size))
            if delta >= .035:
                return False
            self.confirmed_element = current.element
            report.updates.append({"reason": "verified unchanged control after inconsistent hit test",
                                   "target_rect": current.rect, "hit_rect": hit_rect, "difference": delta})
            return True

        control = next((c for c in self.controls if c.contains(point)), None)
        if control:
            live = control.live_point(point, confirm=confirm)
            if not live:
                report.stopped = "The observed control disappeared, changed or is covered. Click not sent."
                return None
            if live != point:
                report.updates.append({"reason": "control moved", "from": point, "to": live})
            if control.kind == IUIA().UIA_dll.UIA_EditControlTypeId:
                self.bind(control.element)
            else:
                self.bind(None)
            return live

        self.bind(None)
        latest = self.capture()
        size = self.grounding.width, self.grounding.height
        target = patch_at(self.screen, point, size)
        if difference(target, patch_at(latest, point, size)) < .035:
            return point
        low, high = target.convert("L").getextrema()
        if self.description and high - low > 32:
            coordinates = self.grounding.generate_coords(self.description, {"screenshot": latest})
            prediction = tuple(self.grounding.resize_coordinates(coordinates))
            if not all(0 <= value < limit for value, limit in zip(prediction, size)):
                report.stopped = f"New prediction {prediction} outside the observed screen. Locate it again."
                return None
            updated = match_near(target, latest, prediction, size)
            if (updated and all(0 <= value < limit for value, limit in zip(updated, size))
                    and difference(target, patch_at(self.capture(), updated, size)) < .035):
                report.updates.append({"reason": "visual target moved", "from": point,
                                       "prediction": prediction, "to": updated})
                return updated
        report.stopped = "The original visual target changed and could not be matched. Click not sent."
        return None

    def check_focus(self, report):
        active = focused()
        if not self.expected or identity(active) == self.expected:
            return True
        try:
            if self.element.CurrentIsEnabled and identity(self.element) == self.expected:
                if (suggestion_in_editor(self.element, active) and identity(focused()) == identity(active)
                        and win32gui.GetForegroundWindow() == report.target[0]):
                    pyautogui.press("esc")
                    report.sent.append("esc (editor suggestions)")
                else:
                    self.element.SetFocus()
                deadline = time.monotonic() + .35
                while time.monotonic() < deadline:
                    if identity(focused()) == self.expected:
                        report.updates.append({"reason": "restored keyboard focus to original control"})
                        return True
                    time.sleep(.02)
        except UI_ERRORS:
            pass
        report.stopped = "The original input control lost focus and could not be restored."
        return False
