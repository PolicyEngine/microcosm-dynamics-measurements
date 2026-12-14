#!/usr/bin/env python3
"""Run source-built anypiab cases and write one machine-readable result per case."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

try:
    from .cases import (Case, check_beneficiaries, dumps, expected_beneficiaries, from_dict,
                        generate_cases, loads, parse_output, to_dict)
except ImportError:
    from cases import (Case, check_beneficiaries, dumps, expected_beneficiaries, from_dict,
                       generate_cases, loads, parse_output, to_dict)


STATUSES = ("ran", "refused", "inconsistent", "crashed")


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate keys before json.loads can discard an earnings amount."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def run_raw(text: str, binary: Path, workdir: Path, timeout: float = 60,
            expected: list[dict] | None = None) -> dict:
    """Run one raw case in an isolated directory; never execute bundled binaries.

    The stem is deliberately short: the vendor reads stdin into char ernfil[80].
    Both the ONEBIGFILE and per-file source configurations accept one such stem.
    Logs and .pia/output files remain available to inspect after the run.

    ``expected`` lists the benefit rows the case must produce (see
    cases.expected_beneficiaries). When omitted it comes from reading ``text``
    with the typed reader, so raw input outside the typed subset must supply
    it. A result is ``ran`` only when the rows match it exactly.
    """
    # PiaRead::read checks EOF immediately after getline (piaread.cpp:83-85).
    # An unterminated record would be discarded even on a successful exit.
    if text and not text.endswith("\n"):
        raise ValueError("The final record must end with a line feed (LF)")
    if expected is None:
        expected = expected_beneficiaries(loads(text))
    binary = Path(binary).resolve()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    input_path = workdir / "case.pia"
    output_path = workdir / "output"
    input_path.write_text(text, encoding="ascii")
    # anypiabdoc.cpp:140-157 opens both files. A reused directory must
    # supply no evidence of its previous run, even if this run writes neither.
    output_path.unlink(missing_ok=True)
    (workdir / "details.out").unlink(missing_ok=True)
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
    raw_output = output_path.read_text(errors="replace") if output_path.exists() else ""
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
    result.update({"status": status, "returncode": returncode, "stdout": stdout,
                   "stderr": stderr, "raw_output": raw_output, "expected_beneficiaries": expected})
    if status == "inconsistent":
        result["messages"].extend(problems)
    result["messages"].extend(line for line in stderr.splitlines() if line)
    result["messages"].extend(line for line in stdout.splitlines()
                              if line and not line.startswith("Reading benefit calculation data from "))
    if message:
        result["messages"].append(message)
    return result


def run_case(case: Case, binary: Path, workdir: Path, timeout: float = 60) -> dict:
    result = run_raw(dumps(case), binary, workdir, timeout, expected_beneficiaries(case))
    result["inputs"] = to_dict(case)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).parent / "work/build/anypiab")
    parser.add_argument("--work-dir", type=Path, default=Path(__file__).parent / "work/generated")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--input", type=Path, help="JSONL of typed case dictionaries; otherwise generate cases")
    parser.add_argument("--output", type=Path, help="Write JSONL to this path instead of stdout")
    args = parser.parse_args(argv)
    if not args.binary.is_file():
        parser.error(f"Source-built binary does not exist: {args.binary}")
    if args.count < 0 or args.timeout <= 0:
        parser.error("Count must be nonnegative and timeout positive")
    summary_path = args.work_dir / "summary.json"
    summary_path.unlink(missing_ok=True)
    if args.input:
        cases = [from_dict(json.loads(line, object_pairs_hook=_unique_object))
                 for line in args.input.read_text().splitlines() if line.strip()]
    else:
        cases = generate_cases(args.count, args.seed)
    counts: Counter[str] = Counter()
    kinds: dict[str, Counter[str]] = {}
    args.work_dir.mkdir(parents=True, exist_ok=True)
    output = args.output.open("w") if args.output else sys.stdout
    try:
        for index, case in enumerate(cases):
            result = run_case(case, args.binary, args.work_dir / f"case-{index + 1:06d}", args.timeout)
            counts[result["status"]] += 1
            kinds.setdefault(case.benefit_type.name.lower(), Counter())[result["status"]] += 1
            output.write(json.dumps(result, sort_keys=True) + "\n")
            output.flush()
    finally:
        if args.output:
            output.close()
    summary = {"seed": args.seed, "attempted": sum(counts.values()),
               **{status: counts[status] for status in STATUSES},
               "by_kind": {kind: dict(count) for kind, count in kinds.items()}, "binary": str(args.binary.resolve())}
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), file=sys.stderr)
    return 1 if counts["crashed"] or counts["inconsistent"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
