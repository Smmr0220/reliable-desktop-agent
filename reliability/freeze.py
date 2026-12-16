"""Pin the formal queue and the source, inputs and local evidence used to qualify it."""

import argparse
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from evaluation.sources import LAB, BASELINE_SHA256, REVISION, RUNTIME, source_files, baseline_files
from . import CASES, ROOT, VERSIONS, slots
from .score import rescore

RUNS = LAB / "runs"
PREVIEWS = RUNS / "reliability-previews"
CONTROLS = {"original": "B1", "no-restore": "B1", "no-control": ("B2", "B3")}


def calibrations():
    for key in CASES:
        yield key, "full"
    for arm, prefix in CONTROLS.items():
        for key in CASES:
            if key.startswith(prefix):
                yield key, arm


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def inputs():
    files = source_files()
    for p in (*baseline_files(), *ROOT.rglob("*")):
        if (
            p.is_file()
            and "__pycache__" not in p.parts
            and (p.suffix in {".py", ".txt", ".xlsx", ".json"} or p.name == "LICENSE")
        ):
            files[p.relative_to(LAB).as_posix()] = digest(p)
    return files


def signature(files):
    return sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def observed_apps(report):
    info = report["environment"]
    data = {info["app"]: info["version"]}
    if report.get("excel_version"):
        data["excel"] = report["excel_version"]
    return data


def check_record(folder, key, arm, fingerprint):
    from .preview import verify

    meta = read(folder / "calibration.json")
    report = read(folder / "result.json")
    if (report["case"], report["arm"]) != (key, arm) or meta.get("source") != fingerprint:
        raise ValueError(f"Different case or source in {folder}")
    if not meta["verified"] or verify(folder) or rescore(folder) != read(folder / "score.json"):
        raise ValueError(f"Unverified calibration in {folder}")
    return report


def evidence(fingerprint):
    candidates = {}
    for meta in PREVIEWS.glob("*/calibration.json"):
        if read(meta).get("source") == fingerprint:
            candidates.setdefault(meta.stat().st_mtime_ns, []).append(meta.parent)
    latest = {}
    for _, folders in sorted(candidates.items()):
        for folder in folders:
            report = read(folder / "result.json")
            latest[report["case"], report["arm"]] = folder
    missing = [key for key in calibrations() if key not in latest]
    if missing:
        raise ValueError(f"No calibration for this source: {missing}")
    records, apps = [], {}
    for key, arm in calibrations():
        folder = latest[key, arm]
        report = check_record(folder, key, arm, fingerprint)
        for app, build in observed_apps(report).items():
            if apps.setdefault(app, build) != build:
                raise ValueError(f"Application changed during calibration: {app}")
        proofs = {p.name: digest(p) for p in folder.iterdir() if p.is_file()}
        records.append(dict(case=key, arm=arm, directory=folder.name, files=proofs))
    return records, apps


def settings():
    from evaluation.actor import model_protocol

    return dict(
        upstream=REVISION,
        baseline_sha256=BASELINE_SHA256,
        source_sha256=RUNTIME["source_digest"](),
        **model_protocol(),
        desktop=[3840, 2160],
        versions=VERSIONS,
        order=list(slots()),
        python=platform.python_version(),
        packages={
            key: version(key)
            for key in (
                "openai",
                "pywin32",
                "pywinauto",
                "pyautogui",
                "openpyxl",
                "websocket-client",
                "pillow",
            )
        },
        cases={
            key: dict(arms=case.arms, origin=case.origin, task=case.instruction)
            for key, case in CASES.items()
        },
        protocol="One new process and disposable profile per slot. Use the same application builds "
        "and test inputs. Code runs only in isolated WSL Ubuntu. The quit candidate is never run. "
        "B1 no-restore stops instead of automatically reactivating. C1 whole-window close "
        "targets the disposable HWND after review. Never pool the ablations or charge rehearsals. "
        "Record all attempts and untriggered cases. Compare matched triggers only. "
        "Pass requires target, preservation and DONE plus the assigned mechanism outcome.",
    )


def freeze():
    files = inputs()
    fingerprint = signature(files)
    records, apps = evidence(fingerprint)
    plan = dict(**settings(), files=files, source_bundle=fingerprint, apps=apps, calibration=records)
    folder = Path(tempfile.mkdtemp(prefix=f"reliability-frozen-{datetime.now():%Y%m%d-%H%M%S}-", dir=RUNS))
    manifest = folder / "protocol.json"
    manifest.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    archive = folder / "frozen-runner.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        z.write(manifest, manifest.name)
        for name in files:
            z.write(LAB / name, name)
    (folder / "SHA256SUMS").write_text(
        "".join(f"{digest(p)}  {p.name}\n" for p in (manifest, archive)), encoding="ascii"
    )
    return folder


def check(folder):
    for line in (folder / "SHA256SUMS").read_text("ascii").splitlines():
        expected, name = line.split("  ", 1)
        if digest(folder / name) != expected:
            raise ValueError(f"Frozen file changed: {name}")
    plan = read(folder / "protocol.json")
    if plan["files"] != inputs() or signature(plan["files"]) != plan["source_bundle"]:
        raise ValueError("Source or data changed since the rehearsal")
    if any(plan[k] != v for k, v in json.loads(json.dumps(settings())).items()):
        raise ValueError("Trial settings changed")
    with ZipFile(folder / "frozen-runner.zip") as z:
        if z.read("protocol.json") != (folder / "protocol.json").read_bytes():
            raise ValueError("Protocol mismatch")
        for name, value in plan["files"].items():
            if sha256(z.read(name)).hexdigest() != value:
                raise ValueError(f"Archive mismatch: {name}")
    records = plan["calibration"]
    if [(r["case"], r["arm"]) for r in records] != list(calibrations()):
        raise ValueError("Missing calibration")
    for r in records:
        path = PREVIEWS / r["directory"]
        for name, expected in r["files"].items():
            if digest(path / name) != expected:
                raise ValueError(f"Evidence changed: {path / name}")
        sample = check_record(path, r["case"], r["arm"], plan["source_bundle"])
        if not observed_apps(sample).items() <= plan["apps"].items():
            raise ValueError("Mismatched application build")
    print(
        "Verified",
        folder.name,
        "files",
        len(plan["files"]),
        "previews",
        len(records),
        "cases",
        len(plan["cases"]),
        "planned slots",
        len(plan["order"]),
    )
    print("Protocol SHA256", digest(folder / "protocol.json"))
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--check", type=Path)
    args = parser.parse_args()
    check(freeze() if args.freeze else args.check.resolve())
