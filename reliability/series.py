"""Run the frozen order, one new process per cell. Never substitute a calibration."""
import argparse
from datetime import datetime
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
import ctypes
import json
import subprocess
import sys
import time

from evaluation.sources import LAB, RUNTIME
from evaluation.desktop import EXECUTABLES
from .freeze import check, inputs, signature, observed_apps, read, rescore, digest
import win32api
import win32gui
import psutil

CHILD = "from reliability.trial import run_case; import sys; run_case(*sys.argv[1:])"


def log(*args):
    print(datetime.now().strftime("%m-%d %H:%M:%S"), *args, flush=True)


def locked():
    return any(p.info["name"].lower() == "logonui.exe" for p in psutil.process_iter(["name"]) if p.info["name"])


def preflight(plan):
    if locked() or not win32gui.GetForegroundWindow():
        raise RuntimeError("Desktop session unavailable")
    if [win32api.GetSystemMetrics(i) for i in (0, 1)] != plan["desktop"]:
        raise RuntimeError("Desktop size changed")
    if signature(inputs()) != plan["source_bundle"]:
        raise RuntimeError("Frozen contents changed")
    for app, path in EXECUTABLES.items():
        info = win32api.GetFileVersionInfo(str(path), "\\")
        version = ".".join(str(n) for word in (info["FileVersionMS"], info["FileVersionLS"])
                           for n in (word >> 16, word & 0xffff))
        if version != plan["apps"][app]:
            raise RuntimeError(f"{app} build changed: {version}")
    for endpoint in (RUNTIME["main_engine_params"](), RUNTIME["ground_engine_params"]()):
        with build_opener(ProxyHandler({})).open(endpoint["base_url"] + "/models", timeout=10) as resp:
            if endpoint["model"] not in [m["id"] for m in json.load(resp)["data"]]:
                raise RuntimeError("Model endpoint changed")


def one(batch, n, case, arm, attempt):
    start = time.monotonic()
    log(f"START {n}", case, arm, "attempt", attempt)
    proc = subprocess.Popen([sys.executable, "-B", "-X", "utf8", "-u", "-c", CHILD, case, arm],
                            cwd=LAB, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    path = None
    line = b""
    while True:
        ln = proc.stdout.readline()
        line += ln
        if not ln:
            break
        if ln.startswith(b"Trial reliability-"):
            path = LAB / "runs" / ln.decode().split()[1]
            log("RUN", path.name, "pid", proc.pid)
            break
        if len(line) > 20000:
            break
    while True:
        try:
            tail, _ = proc.communicate(timeout=50)
            break
        except subprocess.TimeoutExpired:
            last = {}
            if path and (path / "events.jsonl").is_file():
                lines = (path / "events.jsonl").read_bytes().splitlines()
                try:
                    last = json.loads(lines[-1])
                except (IndexError, ValueError):
                    pass
            log("LOCKED" if locked() else "ACTIVE", n, case, arm,
                round(time.monotonic()-start), "s", last.get("step"), last.get("event"), last.get("index",""))
    transcript = line + tail
    (batch / f"{n:02}-{attempt}.log").write_bytes(transcript)
    if proc.returncode or not path or not (path / "score.json").is_file():
        raise RuntimeError(f"Child stopped: {proc.returncode}, see {n:02}-{attempt}.log")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path, metavar="FROZEN_DIRECTORY",
                        help="Run or resume the desktop queue from a local, verified freeze.")
    frozen = parser.parse_args().run.resolve()
    plan = check(frozen)
    batch = frozen / "formal"
    batch.mkdir(exist_ok=True)
    index = batch / "attempts.jsonl"
    attempts = [json.loads(x) for x in index.read_bytes().splitlines()] if index.exists() else []
    complete = {r["slot"] for r in attempts if r["scored"]}
    log("Batch", batch, "protocol", digest(frozen / "protocol.json"))
    for n, pair in enumerate(plan["order"], 1):
        if n in complete:
            continue
        if (batch / "pause").exists():
            log("PAUSED before", n)
            return
        case, arm = pair["case"], pair["arm"]
        preflight(plan)
        attempt = 1 + sum(r["slot"] == n for r in attempts)
        path = one(batch, n, case, arm, attempt)
        r, s = read(path/"result.json"), read(path/"score.json")
        if s != rescore(path) or r["mode"] != "trial" or (r["case"], r["arm"]) != (case, arm):
            raise RuntimeError(f"Unmatched trial {path.name}")
        if r.get("environment") and not observed_apps(r).items() <= plan["apps"].items():
            raise RuntimeError(f"Different build {path.name}")
        entry = dict(slot=n, attempt=attempt, directory=path.name, **s,
                     hashes={p.name:digest(p) for p in path.iterdir() if p.is_file()})
        with index.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False)+"\n")
        log("RESULT", n, case, arm, s["termination"], "valid", s["valid"], "scored", s["scored"],
            "trigger", s["triggered"], "pass", s["case_passed"], "steps", s["steps"],
            "calls", s["calls"], "time", s["seconds"], str(r.get("error",""))[:240])
        if not s["scored"]:
            log("CHECK", path.name)
            return
        complete.add(n)
    log("END", len(complete), "slots")


if __name__ == "__main__":
    power = ctypes.windll.kernel32.SetThreadExecutionState
    power(0x80000003)
    try:
        main()
    finally:
        power(0x80000000)
