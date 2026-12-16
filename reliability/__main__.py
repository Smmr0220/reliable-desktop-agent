"""Offline inspection only. No screen access, scoring, model calls or process launch."""

import argparse
from collections import Counter
from dataclasses import asdict
import json

from . import CASES, slots


def describe(case):
    return dict(asdict(case), origin=case.origin, arms=case.arms, candidate=case.candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", choices=CASES)
    mode.add_argument("--json", action="store_true", help="Print the expanded cases and planned comparisons")
    args = parser.parse_args()
    if args.case:
        out = describe(CASES[args.case])
    elif args.json:
        out = dict(cases=[describe(c) for c in CASES.values()], slots=list(slots()))
    else:
        counts = Counter(c.id[0] for c in CASES.values())
        trials = Counter(s["case"][0] for s in slots())
        for group, title in zip("ABCD", ("核验与恢复", "动态执行", "工作状态保护", "自主交付")):
            print(f"{group}  {title}  {counts[group]} 个用例  {trials[group]} 轮")
        print(f"合计 {len(CASES)} 个用例，计划 {trials.total()} 轮。仅查看题单。")
        return
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
