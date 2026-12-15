#!/usr/bin/env python3
"""Run source-built anypiab cases and write one machine-readable result per case."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

try:
    from .cases import (Case, check_beneficiaries, dumps, expected_beneficiaries, from_dict,
                        generate_cases, loads, parse_output, to_dict)
except ImportError:
    from cases import (Case, check_beneficiaries, dumps, expected_beneficiaries, from_dict,
                       generate_cases, loads, parse_output, to_dict)


STATUSES = ("ran", "refused", "inconsistent", "crashed")


def start_run(directory: Path, run_id: str | None = None) -> str:
    """Publish the current run before validation or any possible skip (CONTRACT §2)."""
    directory.mkdir(parents=True, exist_ok=True)
    run_id = run_id or uuid4().hex
    (directory / "run-id").write_text(run_id + "\n")
    return run_id


def current_run_id(directory: Path) -> str:
    marker = directory / "run-id"
    run_id = marker.read_text().strip() if marker.exists() else ""
    if not run_id:
        raise ValueError(f"Missing run ID in {directory}")
    return run_id


def require_run(result: dict, run_id: str) -> dict:
    if not run_id or result.get("run_id") != run_id:
        raise ValueError(f"Missing or mismatched run ID, expected {run_id}")
    return result


def prepare_case(directory: Path, run_id: str | None = None) -> str:
    """Keep SSA's files intact and associate fresh outputs with a run by directory."""
    for name in ("output", "details.out"):
        (directory / name).unlink(missing_ok=True)
    return start_run(directory, run_id)


def read_artifact(path: Path, run_id: str) -> str:
    if current_run_id(path.parent) != run_id:
        raise ValueError(f"Wrong run for {path}")
    # CONTRACT §2: a one-to-one byte mapping preserves even CR and CRLF
    # in the JSON string and in comparisons with the ASCII pins.
    return path.read_bytes().decode("latin-1")


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate keys before json.loads can discard an earnings amount."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def run_raw(text: str, binary: Path, workdir: Path, timeout: float = 60,
            expected: list[dict] | None = None, *, run_id: str | None = None) -> dict:
    """Run one raw case in an isolated directory; never execute bundled binaries.

    The stem is deliberately short: the vendor reads stdin into char ernfil[80].
    Both the ONEBIGFILE and per-file source configurations accept one such stem.
    Logs and .pia/output files remain available to inspect after the run.

    ``expected`` lists the benefit rows the case must produce (see
    cases.expected_beneficiaries). Supplying it never bypasses CONTRACT §3.
    """
    case = loads(text)
    if expected is None:
        expected = expected_beneficiaries(case)
    binary = Path(binary).resolve()
    workdir = Path(workdir)
    run_id = prepare_case(workdir, run_id)
    input_path = workdir / "case.pia"
    output_path = workdir / "output"
    input_path.write_bytes(dumps(case).encode("ascii"))
    crashed, message = False, None
    try:
        process = subprocess.run([str(binary)], input="case\n", cwd=workdir,
                                 capture_output=True, text=True, timeout=timeout)
        returncode, stdout, stderr = process.returncode, process.stdout, process.stderr
        crashed = returncode not in (0, 1, 2)
    except subprocess.TimeoutExpired as error:
        returncode = None
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        crashed, message = True, f"Timed out after {timeout} seconds"
    except OSError as error:
        returncode, stdout, stderr = None, "", str(error)
        crashed, message = True, "Could not start the source-built calculator"
    (workdir / "stdout.log").write_text(stdout + f"\nEXIT_CODE={returncode}\n")
    (workdir / "stderr.log").write_text(stderr + f"\nEXIT_CODE={returncode}\n")
    raw_output = read_artifact(output_path, run_id) if output_path.exists() else ""
    try:
        result = parse_output(raw_output)
    except ValueError as error:
        result = parse_output("")
        crashed, message = True, f"Output parser error: {error}"
    # A successful calculation must include every beneficiary row,
    # even when the worker is uninsured.
    problems = check_beneficiaries(result, expected)
    if crashed:
        status = "crashed"
    elif returncode in (1, 2):
        status = "refused"
    elif problems:
        status = "inconsistent"
    else:
        status = "ran"
    result.update({"run_id": run_id, "status": status, "returncode": returncode, "stdout": stdout,
                   "stderr": stderr, "raw_output": raw_output, "expected_beneficiaries": expected})
    if status == "inconsistent":
        result["messages"].extend(problems)
    result["messages"].extend(line for line in stderr.splitlines() if line)
    result["messages"].extend(line for line in stdout.splitlines()
                              if line and not line.startswith("Reading benefit calculation data from "))
    if message:
        result["messages"].append(message)
    return result


def run_case(case: Case, binary: Path, workdir: Path, timeout: float = 60,
             run_id: str | None = None) -> dict:
    result = run_raw(dumps(case), binary, workdir, timeout, expected_beneficiaries(case), run_id=run_id)
    result["inputs"] = to_dict(case)
    return result


def _start_cli(args: argparse.Namespace) -> str:
    marker = args.work_dir / "run-id"
    previous = marker.read_text().strip() if marker.exists() else None
    run_id = start_run(args.work_dir)
    summary_path = args.work_dir / "summary.json"
    summary_path.unlink(missing_ok=True)
    # Invalidate only our own earlier result stream, never an unrelated file
    # supplied as --output on a failed invocation.
    if previous and args.output and args.output.is_file() and args.output != args.input:
        with args.output.open("rb") as stream:
            try:
                first = json.loads(stream.readline())
            except ValueError:
                first = None
        if isinstance(first, dict) and first.get("run_id") == previous:
            args.output.unlink()
    return run_id


def main(argv: list[str] | None = None) -> int:
    paths = argparse.ArgumentParser(add_help=False)
    paths.add_argument("--work-dir", type=Path, default=Path(__file__).parent / "work/generated")
    paths.add_argument("--input", type=Path, help="JSONL of typed case dictionaries; otherwise generate cases")
    paths.add_argument("--output", type=Path, help="Write JSONL to this path instead of stdout")
    parser = argparse.ArgumentParser(description=__doc__, parents=[paths])
    parser.add_argument("--binary", type=Path, default=Path(__file__).parent / "work/build/anypiab")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=60)
    # Even an invalid count or timeout starts a new run. Help is read-only.
    destinations, rest = paths.parse_known_args(argv)
    if "-h" in rest or "--help" in rest:
        parser.print_help()
        parser.exit()
    run_id = _start_cli(destinations)
    summary_path = destinations.work_dir / "summary.json"
    args = parser.parse_args(argv)
    if not args.binary.is_file():
        parser.error(f"Source-built binary does not exist: {args.binary}")
    if args.count < 0 or args.timeout <= 0:
        parser.error("Count must be nonnegative and timeout positive")
    if args.input:
        cases = [from_dict(json.loads(line, object_pairs_hook=_unique_object))
                 for line in args.input.read_text().splitlines() if line.strip()]
    else:
        cases = generate_cases(args.count, args.seed)
    counts: Counter[str] = Counter()
    kinds: dict[str, Counter[str]] = {}
    output = args.output.open("w") if args.output else sys.stdout
    try:
        for index, case in enumerate(cases):
            result = run_case(case, args.binary, args.work_dir / f"case-{index + 1:06d}", args.timeout, run_id)
            require_run(result, run_id)
            counts[result["status"]] += 1
            kinds.setdefault(case.benefit_type.name.lower(), Counter())[result["status"]] += 1
            output.write(json.dumps(result, sort_keys=True) + "\n")
            output.flush()
    finally:
        if args.output:
            output.close()
    summary = {"run_id": run_id, "seed": args.seed, "attempted": sum(counts.values()),
               **{status: counts[status] for status in STATUSES},
               "by_kind": {kind: dict(count) for kind, count in kinds.items()}, "binary": str(args.binary.resolve())}
    require_run(summary, current_run_id(args.work_dir))
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), file=sys.stderr)
    return 1 if counts["crashed"] or counts["inconsistent"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
