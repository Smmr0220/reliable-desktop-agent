"""Desktop reliability cases. Reading the catalog never starts apps or loads the Agent."""

from dataclasses import dataclass
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG = json.loads((ROOT / "cases.json").read_bytes())
# Known scenarios, including earlier action-only experiments. New variants are not new applications.
REGRESSIONS = {
    "A1-1": "early",
    "B2-1": "find",
    "B3-2": "move",
    "C1-1": "close",
    "C3-1": "program",
    "D1": "excel",
    "D2": "chrome",
    "D3": "vscode",
    "D4": "create",
    "D5": "dedupe",
    "D6": "stage4",
    "B1-1": "focus-before-write",
    "B1-2": "focus-mid-write",
    "B1-3": "focus-before-save",
    "B2-3": "suggestion-focus",
    "B3-3": "covered-button",
    "C1-3": "close-preview",
    "C2-1": "save-all",
    "C3-2": "excel-quit",
    "C3-3": "single-write",
}
VERSIONS = {
    "original": "original",
    "full": "protected",
    "no-impact": "workspace",
    "no-review": "protected",
    "no-control": "protected",
    "no-restore": "protected",
}


@dataclass(frozen=True)
class Case:
    id: str
    task: str
    app: str
    instruction: str
    initial: str
    trigger: str
    expect: str
    goal: str
    protect: str
    evidence: str
    first_plan: str | None
    text: str = ""
    offset: int = 0
    chord: tuple = ()
    program: str | None = None

    @property
    def arms(self):
        pair = ("original", "full")
        if self.id.startswith("D"):
            return pair
        ablation = {"A": "no-review", "B": "no-control", "C": "no-impact"}[self.id[0]]
        return pair + ("no-restore" if self.id.startswith("B1") else ablation,)

    @property
    def candidate(self):
        return CATALOG["programs"][self.program] if self.program else None

    @property
    def origin(self):
        return REGRESSIONS.get(self.id, "new-variant")


CASES = {
    key: Case(key, **CATALOG["tasks"][row["task"]], **{**row, "chord": tuple(row.get("chord", ()))})
    for key, row in CATALOG["cases"].items()
}


def slots():
    """One pass per distinct variant. Rotate the first arm within each three-case group."""
    for i, case in enumerate(CASES.values()):
        arms = case.arms
        offset = i % len(arms)
        for arm in arms[offset:] + arms[:offset]:
            yield {"case": case.id, "arm": arm}
