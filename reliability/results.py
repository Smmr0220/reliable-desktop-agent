"""Recount the public CSV or independently rescore a local, completed desktop run."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path

from . import ROOT, slots
from .score import rescore


def local_attempts(frozen):
    index = frozen / "formal" / "attempts.jsonl"
    for line in index.read_bytes().splitlines():
        row = json.loads(line)
        run = frozen.parent / row["directory"]
        for name, expected in row["hashes"].items():
            if sha256((run / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f"Changed evidence in {run.name}/{name}")
        score = rescore(run)
        if score != json.loads((run / "score.json").read_bytes()) or any(row[k] != v for k, v in score.items()):
            raise ValueError(f"Record mismatch in {run.name}")
        yield row


def published_attempts():
    with (ROOT.parent / "results" / "attempts.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            for name in ("slot", "attempt", "calls", "steps", "scored", "case_passed", "done_joint"):
                row[name] = int(row[name])
            yield row


def summarize(rows):
    plan = list(slots())
    scored, first, attempts = {}, {}, defaultdict(int)
    for row in rows:
        n = row["slot"]
        if n != len(scored) + 1 or n > len(plan) or any(row[k] != v for k, v in plan[n - 1].items()):
            raise ValueError(f"Unexpected order at slot {n}")
        attempts[n] += 1
        if row["attempt"] != attempts[n]:
            raise ValueError(f"Unexpected attempt number at slot {n}")
        if row["scored"] or row["steps"] or row["calls"]:
            first.setdefault(n, row)
        if row["scored"]:
            scored[n] = row

    groups = defaultdict(list)
    for row in scored.values():
        group, arm = row["case"][0], row["arm"]
        groups[group, arm].append(row)
        if group != "D" and arm in ("full", "original"):
            groups["ABC", arm].append(row)
    print(f"Attempts {sum(attempts.values())}   Scored {len(scored)}/{len(plan)}")
    print(f"{'Group':6} {'Version':12} {'Pass':>7} {'First':>7} {'Done':>7} {'Calls':>7}")
    for (group, arm), records in sorted(groups.items()):
        passed = sum(r["case_passed"] for r in records)
        initial = sum(first[r["slot"]]["case_passed"] for r in records)
        done = sum(r["done_joint"] for r in records)
        calls = sum(r["calls"] for r in records)
        print(f"{group:6} {arm:12} {passed:4}/{len(records):<2} {initial:7} {done:7} {calls:7}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, help="Local freeze folder containing the formal run")
    folder = parser.parse_args().local
    summarize(local_attempts(folder.resolve()) if folder else published_attempts())
