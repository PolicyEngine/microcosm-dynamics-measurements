#!/usr/bin/env python3
"""Compare both programs and retain all cases, counterfactuals and witnesses."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import get_ident

from causes import SWITCHES, explain
from evidence import run
from fetch_ours import fetch
from people import FAMILIES, boundaries, generate
from pinned import BINARY, WORK, run_cases
from shrink import differences, shrink, size

RUN_LIMITS = [
    (
        "Agreement covers benefit amounts. It does not verify every step our code took. "
        "An error that changes no amount for a family can go undetected for that family."
    ),
    "SSA's printed regular earnings are not compared with the input file.",
]

BUCKETS = (
    "agreed",
    "disagreed",
    "open",
    "refused_ssa",
    "refused_ours",
    "not_insured",
    "currently_only_widow",
    "crashed_ssa",
    "inconsistent_ssa",
)


def summarize(records, count, run_id):
    buckets = Counter(dict.fromkeys(BUCKETS, 0))
    hits, causes, refusals, methods, checks = (Counter() for _ in range(5))
    for person, row in records:
        run_cases.require_run(row, run_id)
        hits.update(boundaries(person))
        buckets[row["bucket"]] += 1
        if row["bucket"] == "disagreed":
            causes[row["cause"]] += 1
        if row["bucket"] == "refused_ours":
            refusals[row["refusal"]] += 1
        if row["status"] != "ran":
            continue
        methods["".join(sorted(set(row["methods"])))] += 1
        audit = row["checks"]
        for name in audit["expected"]:
            checks[name] += 1
        checks["indexed_years"] += audit["indexed_years"]
        checks["index_witness"] += audit["index_witness"]
        checks.update("different_" + k for k in audit["mismatches"])
        if set(row["methods"]) == {"L"} and row["wage_only"]:
            checks["wage_controls"] += 1
            checks["wage_control_failures"] += row["wage_only"] != row["ssa"]
    assert set(buckets) == set(BUCKETS)
    assert count == sum(buckets.values()) == len(records)
    assert buckets["disagreed"] == sum(causes.values())
    assert buckets["refused_ours"] == sum(refusals.values())
    return dict(
        run_id=run_id,
        attempted=count,
        **buckets,
        causes=causes,
        reasons=refusals,
        boundaries=hits,
        methods=methods,
        checks=checks,
    )


def annotate_uninsured(person, row):
    if "payable_indices" in row:
        full = row.get("full_family", row)
        keys = differences(full)
        row["relatives"] = [
            {
                "relationship": member.relationship,
                "requires_fully": i not in row["payable_indices"],
                "differences": [k for k in keys if k.startswith(f"{i}.")],
            }
            for i, member in enumerate(person.relatives)
        ]
        row["nonpayable"]["differences"] = [k for k in keys if k in row["nonpayable"]["ssa"]]
        return
    if row["bucket"] == "not_insured" and (keys := differences(row)):
        detail = row.setdefault("nonpayable", {"cause": "open", "trials": {}})
        detail["differences"] = keys
        if detail["cause"] == "open":
            row.update(bucket="open", differences=keys)


def specimens(records):
    by_name = defaultdict(list)
    for person, row in records:
        if row["bucket"] == "open":
            by_name["open-" + row["id"]].append((person, row))
        elif row["bucket"] == "disagreed":
            by_name[row["cause"]].append((person, row))
    for name, cases in sorted(by_name.items()):
        yield name, min(cases, key=lambda case: size(case[0]))


def write(path, data, *, indent=None):
    path.with_suffix(".tmp").write_text(
        json.dumps(data, indent=indent, sort_keys=True, default=str) + "\n"
    )
    path.with_suffix(".tmp").replace(path)


def compare(families, count, seed, workers, output):
    output = Path(output)
    if output.suffix != ".json":
        output /= "results.json"
    root = output.parent
    run_id = run_cases.start_run(root)
    summary = root / "summary.json"
    summary.unlink(missing_ok=True)
    output.unlink(missing_ok=True)
    small = root / "smallest"
    run_cases.start_run(small, run_id)
    for path in small.glob("*.json"):
        path.unlink()
    revisions = fetch(verify=True)
    if not BINARY.is_file():
        raise FileNotFoundError(BINARY)
    records = []
    totals = {}
    with TemporaryDirectory(dir=root) as temp, ThreadPoolExecutor(workers) as pool:

        def evaluate(person, family):
            directory = Path(temp) / str(get_ident())
            row = explain(person, run(person, family, directory, run_id))
            if row["bucket"] in ("open", "disagreed"):
                row["differences"] = differences(row)
            return row

        def minimize(item):
            name, (person, row) = item
            witness, result, tried = shrink(person, row, evaluate)
            write(
                small / f"{name}.json",
                dict(
                    result,
                    person=witness.facts(),
                    source=row["id"],
                    shrink_attempts=tried,
                    limits=[*result["limits"], *RUN_LIMITS],
                ),
                indent=2,
            )
            return name, tried

        for family in families:
            people = list(generate(family, count, seed))
            rows = pool.map(evaluate, people, [family] * count)
            batch = list(zip(people, rows, strict=True))
            for index, (person, row) in enumerate(batch):
                annotate_uninsured(person, row)
                row.update(id=f"{family}-{index}", person=person.facts())
            totals[family] = summarize(batch, count, run_id)
            records.extend(batch)
            print(family, totals[family]["causes"], "open", totals[family]["open"], flush=True)
        smallest = dict(pool.map(minimize, specimens(records)))

    metadata = {
        "run_id": run_id,
        "seed": seed,
        "count": count,
        "revisions": revisions,
        "families": totals,
        "smallest": smallest,
        "ssa_build": "3d85a67",
        "limits": RUN_LIMITS,
        "switches": {name: asdict(spec) for name, spec in SWITCHES.items()},
    }
    if run_cases.current_run_id(root) != run_id:
        raise ValueError("Output directory reused during run")
    write(output, dict(metadata, cases=[row for _, row in records]))
    write(summary, metadata, indent=2)
    return metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("all", *FAMILIES), default="all")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--count", type=int, default=100, help="attempts per family")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--output", type=Path, default=WORK / "comparison")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("count must be positive")
    families = FAMILIES if args.family == "all" else (args.family,)
    compare(families, args.count, args.seed, args.workers, args.output)


if __name__ == "__main__":
    main()
