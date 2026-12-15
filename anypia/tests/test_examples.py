"""Compare SSA's shipped examples with the separately downloaded guide.

Passing requires agreement on every field the guide documents. An expected
failure requires both the pinned guide comparisons and the exact text of
SSA's batch output, including fields absent from the guide. The detailed
report supplies selected guide fields and has separate earnings checks.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import warnings

import pytest

ANYPIA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ANYPIA.parent))
from anypia.cases import check_beneficiaries, expected_beneficiaries, from_dict, parse_output
from anypia.run_cases import current_run_id, prepare_case, read_artifact, require_run, run_raw, start_run
from anypia.tests.report_examples import clear_summary

FIXTURES = Path(__file__).parent / "fixtures"
GUIDE = {item["number"]: item for item in json.loads((FIXTURES / "guide-examples.json").read_text())}
TYPED = json.loads((FIXTURES / "typed-examples.json").read_text())
KNOWN = json.loads((FIXTURES / "known-differences.json").read_text())["examples"]
BINARY = Path(os.environ.get("ANYPIA_BINARY", str(ANYPIA / "work/build/anypiab"))).resolve()
SOURCE_BINARY = Path(os.environ.get("ANYPIA_SOURCE_BINARY", str(BINARY.with_name("anypiatest")))).resolve()
WORK = ANYPIA / "work/examples"


class StaleKnownDifference(UserWarning):
    """A listed example now reproduces the guide; remove its pinned entry."""


def split_examples(text: str) -> dict[int, str]:
    """The first two columns hold record type; 01 starts each worker."""
    cases = re.split(r"(?m)(?=^01)", text)
    result = {}
    for case in cases:
        if not case:
            continue
        name = re.search(r"^16Sample (\d+)\s*$", case, re.MULTILINE | re.IGNORECASE)
        if not name:
            raise ValueError("SSA example is missing its Sample number")
        number = int(name[1])
        if number in result:
            raise ValueError(f"Duplicate SSA example {number}")
        result[number] = case
    return result


INPUTS = split_examples((FIXTURES / "batch-examples.pia").read_bytes().decode("ascii"))


def observed_amounts(parsed: dict, details: str) -> dict[str, str | list[str]]:
    """Map guide labels only to fields actually emitted by the SSA program."""
    amounts: dict[str, str | list[str]] = {}
    # OnePage.cpp:145-169 stars the PIA and adds "*Based on <method>" unless
    # the ordinary wage-indexed method (or no method) set highPia.
    footnote = re.search(r"^\s*\*Based on (.+?)\s*$", details, re.MULTILINE)
    # OnePage.cpp:171-184 prints every applicable method except WAGE_IND (line 173).
    methods = {title: amount.replace(",", "") for title, amount in
               re.findall(r"^ {3,}(\S.*?) PIA: ([\d,]+\.\d{2})\s*$", details, re.MULTILINE)}
    if parsed["primary_insurance_amount"] is not None:
        amounts["PIA"] = parsed["primary_insurance_amount"]
        amounts["MFB"] = parsed["maximum_family_benefit"]
        if footnote is None:
            amounts["regular PIA"] = parsed["primary_insurance_amount"]
    if footnote is not None and "Wage-Indexed Formula Non-Freeze (1977 Act)" in methods:
        # Another method won, so highPia is not the regular PIA and the
        # report never prints the WAGE_IND result. The guide's regular PIA
        # (sample 22) is compared with the non-freeze method's printed line.
        amounts["regular PIA"] = methods["Wage-Indexed Formula Non-Freeze (1977 Act)"]
    if "Child-Care Dropout Year Method" in methods:
        amounts["childcare dropout year PIA"] = methods["Child-Care Dropout Year Method"]
    benefits = parsed["benefits"]
    if len(benefits) == 1:
        amounts["MBA"] = benefits[0]["benefit"]
    selected_widow = [row for row in benefits if row["method"] == "W" and row["bic"][0] in "DW"]
    if len(selected_widow) == 1:
        # These post-1973 widow samples have benefit factor 1.0. The source
        # assigns reindexed piaEnt to fullBenefit when method W wins:
        # piadata/piacal.cpp:205-214; piaparms.cpp:1198-1240.
        amounts["re-indexed widow(er) guarantee PIA"] = selected_widow[0]["full_benefit"]
    widows = [row["benefit"] for row in benefits if row["bic"].startswith("W")]
    children = [row["benefit"] for row in benefits if row["bic"].startswith("C")]
    if len(widows) == 1:
        amounts["disabled widow MBA"] = widows[0]
    if children:
        amounts["child MBA (two)"] = children
    return amounts


def guide_values(number: int) -> dict[str, str | list[str]]:
    """The guide's documented fields, in the form observed_amounts produces."""
    return {field: [amount, amount] if field == "child MBA (two)" else amount
            for field, amount in GUIDE[number]["expected"].items()}


def start_examples() -> str:
    """One ID for the entire selected suite, including skipped cases (CONTRACT §2)."""
    run_id = start_run(WORK)
    clear_summary(WORK.parent)
    return run_id


def prepare_comparison(directory: Path) -> Path:
    """Clear evidence before launch, even if the rerun never writes a report."""
    clear_summary(WORK.parent)
    comparison = directory / "comparison.json"
    comparison.unlink(missing_ok=True)
    return comparison


def execute_example(number: int) -> dict:
    """Run SSA's raw record text; the typed fixture only supplies expected rows."""
    directory = WORK / f"sample-{number:02d}"
    comparison = prepare_comparison(directory)
    run_id = current_run_id(WORK)
    expected_rows = expected_beneficiaries(from_dict(TYPED[f"guide-{number}"]))
    run = run_raw(INPUTS[number], BINARY, directory, timeout=120, expected=expected_rows, run_id=run_id)
    require_run(run, run_id)
    report = directory / "details.out"
    details = read_artifact(report, run_id) if report.exists() else ""
    if run["status"] == "ran":
        assert details.strip(), f"Missing or empty {report}"
    observed = observed_amounts(run, details)
    guide = guide_values(number)
    compared = {field: observed.get(field) for field in guide}
    different = {field: {"expected": guide[field], "actual": compared[field]}
                 for field in guide if compared[field] != guide[field]}
    pin = KNOWN.get(str(number))
    pinned = (run["status"] == "ran" and bool(different) and pin is not None
              and compared == pin["observed"] and run["raw_output"] == pin["output"])
    result = {"run_id": run_id, "number": number, "guide_pdf_page": GUIDE[number]["pdf_page"],
              "guide_computation_year": GUIDE[number]["computation_year"],
              "source_computation_year": 2025, "status": run["status"], "returncode": run["returncode"],
              "guide": guide, "compared": compared, "different": different, "output": run["raw_output"],
              "observed_mapped_fields": observed, "calculator_messages": run["messages"],
              "reproduced": run["status"] == "ran" and not different,
              "known_difference": pinned}
    require_run(result, current_run_id(WORK))
    comparison.write_text(json.dumps(result, indent=2) + "\n")
    return result


def require_binary() -> None:
    if not BINARY.is_file():
        pytest.skip("Build source with anypia/build.sh before executing SSA examples")


def test_example_inventory():
    assert len(GUIDE) == 30
    assert set(INPUTS) == set(GUIDE) == set(range(1, 31))
    assert all(item["computation_year"] == 2026 and item["expected"] for item in GUIDE.values())


def test_sample_22_cannot_reuse_stale_details(monkeypatch, tmp_path):
    """Replay good benefit rows without the report that establishes regular PIA."""
    monkeypatch.setattr(sys.modules[__name__], "WORK", tmp_path / "examples")
    run_id = start_examples()
    directory = WORK / "sample-22"
    report = directory / "details.out"
    comparison = directory / "comparison.json"
    summaries = [tmp_path / "example-results.json", tmp_path / "example-results-table.md"]

    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(
            "000-00-0022 01/15/1966 1567.00 2350.40 1567.00  33 and  0 months Y T\n")
        if write_details:
            report.write_text("      *Based on Child-Care Dropout Year Method\n"
                              "         Wage-Indexed Formula Non-Freeze (1977 Act) PIA: 1,468.00\n"
                              "         Child-Care Dropout Year Method PIA: 1,567.00\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    write_details = True
    assert require_run(execute_example(22), run_id)["reproduced"]
    assert comparison.is_file()
    for summary in summaries:
        summary.write_text("previous run")
    write_details = False
    with pytest.raises(AssertionError, match="details.out"):
        execute_example(22)
    assert not report.exists()
    assert not comparison.exists()
    assert all(not summary.exists() for summary in summaries)


@pytest.mark.parametrize("change", ["MFB", "comparison"])
def test_sample_18_requires_both_pins(monkeypatch, tmp_path, change):
    monkeypatch.setattr(sys.modules[__name__], "WORK", tmp_path / "examples")
    run_id = start_examples()
    pin = KNOWN["18"]
    output = pin["output"]

    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(output)
        (kwargs["cwd"] / "details.out").write_text("Sample 18\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    assert require_run(execute_example(18), run_id)["known_difference"]
    if change == "MFB":
        output = output.replace("5922.50", "5922.59")
    else:
        monkeypatch.setitem(pin["observed"], "PIA", "3383.89")
    execute_example(18)
    result = json.loads((WORK / "sample-18/comparison.json").read_text())
    require_run(result, run_id)
    assert result["status"] == "ran" and result["different"]
    assert not result["reproduced"] and not result["known_difference"]


def test_embedded_failure_clears_previous_comparison(monkeypatch, tmp_path):
    monkeypatch.setattr(sys.modules[__name__], "WORK", tmp_path / "examples")
    start_examples()
    monkeypatch.setattr(sys.modules[__name__], "BINARY", Path(sys.executable))
    monkeypatch.setattr(sys.modules[__name__], "SOURCE_BINARY", Path(sys.executable))
    comparison = WORK / "embedded-source-sample/comparison.json"
    comparison.parent.mkdir(parents=True)
    comparison.write_text("{}")

    def failed_launch(*args, **kwargs):
        raise OSError("failed launch")

    monkeypatch.setattr(subprocess, "run", failed_launch)
    with pytest.raises(OSError, match="failed launch"):
        test_embedded_source_example()
    assert not comparison.exists()
    comparison.write_text("{}")
    monkeypatch.setattr(sys.modules[__name__], "SOURCE_BINARY", tmp_path / "missing")
    with pytest.raises(pytest.skip.Exception):
        test_embedded_source_example()
    assert not comparison.exists()


def test_known_differences_table_is_well_formed():
    """Each batch output belongs to its sample and the comparison differs from the guide."""
    assert set(KNOWN) <= {str(number) for number in GUIDE}
    for key, entry in KNOWN.items():
        guide = guide_values(int(key))
        parsed = parse_output(entry["output"])
        expected = expected_beneficiaries(from_dict(TYPED[f"guide-{key}"]))
        assert check_beneficiaries(parsed, expected) == [], key
        assert set(entry["observed"]) == set(guide), key
        assert entry["differs_from_guide"] == sorted(field for field in guide if entry["observed"][field] != guide[field]), key
        assert entry["differs_from_guide"], key


@pytest.mark.parametrize("number", range(1, 31), ids=lambda number: f"ssa-sample-{number}")
def test_documented_example(number):
    """Require both the pinned guide comparisons and the complete batch output to xfail."""
    require_binary()
    result = require_run(execute_example(number), current_run_id(WORK))
    assert result["status"] == "ran", result
    pinned = KNOWN.get(str(number))
    if result["reproduced"]:
        if pinned is not None:
            warnings.warn(StaleKnownDifference(
                f"Sample {number} now reproduces the guide; remove it from known-differences.json"))
        return
    if pinned is not None:
        assert result["known_difference"], (result["compared"], pinned["observed"],
                                            result["output"], pinned["output"])
        pytest.xfail(f"Pinned difference from the guide, cause unconfirmed: {json.dumps(result['different'])}")
    pytest.fail(f"Sample {number} differs from the guide: {json.dumps(result['different'])}")


def test_embedded_source_example():
    """Run SSA's compiled-in sample natively and through its record translation.

    It has no documented numeric baseline, so the check is agreement: the
    native AnypiaTestDoc run and the translated records (also the typed
    fixture) must give byte-identical output with the expected rows.
    """
    native = WORK / "embedded-source-sample"
    comparison = prepare_comparison(native)
    require_binary()
    if not SOURCE_BINARY.is_file():
        pytest.skip("build.sh also links work/build/anypiatest, SSA's embedded sample")
    run_id = current_run_id(WORK)
    prepare_case(native, run_id)
    process = subprocess.run([str(SOURCE_BINARY)], input="", text=True, cwd=native, capture_output=True, timeout=120)
    (native / "stdout.log").write_text(process.stdout)
    (native / "stderr.log").write_text(process.stderr + f"\nEXIT_CODE={process.returncode}\n")
    output = read_artifact(native / "output", run_id) if (native / "output").exists() else ""
    parsed = parse_output(output)
    expected_rows = expected_beneficiaries(from_dict(TYPED["embedded-source-sample"]))
    translated = run_raw((FIXTURES / "embedded-source-sample.pia").read_bytes().decode("ascii"), BINARY,
                         WORK / "embedded-source-sample-translated", timeout=120, expected=expected_rows, run_id=run_id)
    require_run(translated, run_id)
    report = {"run_id": run_id, "returncode": process.returncode, "documented_numeric_baseline": None,
              "source": "vendor/anypiab/anypiatestdoc.cpp:133-157", "observed": parsed,
              "translated_status": translated["status"],
              "translated_output_identical": translated["raw_output"] == output}
    require_run(report, current_run_id(WORK))
    comparison.write_text(json.dumps(report, indent=2) + "\n")
    assert process.returncode == 0, report
    assert check_beneficiaries(parsed, expected_rows) == [], report
    assert translated["status"] == "ran", translated
    assert translated["raw_output"] == output, report
