"""Compare SSA's shipped examples to the guide, without adopting actuals as goldens.

The baseline is the separately downloaded guide, not a saved run of the port.
An example passes only when every field the guide documents matches. Examples
that do not reproduce the guide today are listed, with every compared value
this pinned build gives, in fixtures/known-differences.json. Such an example
is an expected failure only while its output equals those pinned values
exactly; any other output fails. The cause of those differences is not
established (see PROGRESS.md).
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
from anypia.run_cases import run_raw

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
        if not case.strip():
            continue
        name = re.search(r"^16Sample (\d+)\s*$", case, re.MULTILINE | re.IGNORECASE)
        if not name:
            raise ValueError("SSA example is missing its Sample number")
        number = int(name[1])
        if number in result:
            raise ValueError(f"Duplicate SSA example {number}")
        result[number] = case.rstrip() + "\n"
    return result


INPUTS = split_examples((FIXTURES / "batch-examples.pia").read_text())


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


def execute_example(number: int) -> dict:
    """Run SSA's raw record text; the typed fixture only supplies expected rows."""
    directory = WORK / f"sample-{number:02d}"
    expected_rows = expected_beneficiaries(from_dict(TYPED[f"guide-{number}"]))
    run = run_raw(INPUTS[number], BINARY, directory, timeout=120, expected=expected_rows)
    details = (directory / "details.out").read_text() if (directory / "details.out").exists() else ""
    observed = observed_amounts(run, details)
    guide = guide_values(number)
    compared = {field: observed.get(field) for field in guide}
    different = {field: {"expected": guide[field], "actual": compared[field]}
                 for field in guide if compared[field] != guide[field]}
    result = {"number": number, "guide_pdf_page": GUIDE[number]["pdf_page"],
              "guide_computation_year": GUIDE[number]["computation_year"],
              "source_computation_year": 2025, "status": run["status"], "returncode": run["returncode"],
              "guide": guide, "compared": compared, "different": different,
              "observed_mapped_fields": observed, "calculator_messages": run["messages"],
              "reproduced": run["status"] == "ran" and not different,
              "known_difference": str(number) in KNOWN}
    (directory / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def require_binary() -> None:
    if not BINARY.is_file():
        pytest.skip("Build source with anypia/build.sh before executing SSA examples")


def test_example_inventory():
    assert len(GUIDE) == 30
    assert set(INPUTS) == set(GUIDE) == set(range(1, 31))
    assert all(item["computation_year"] == 2026 and item["expected"] for item in GUIDE.values())


def test_known_differences_table_is_well_formed():
    """Each pinned entry pins every field the guide documents, and differs from it."""
    assert set(KNOWN) <= {str(number) for number in GUIDE}
    for key, entry in KNOWN.items():
        guide = guide_values(int(key))
        assert set(entry["observed"]) == set(guide), key
        assert entry["differs_from_guide"] == sorted(field for field in guide if entry["observed"][field] != guide[field]), key
        assert entry["differs_from_guide"], key


@pytest.mark.parametrize("number", range(1, 31), ids=lambda number: f"ssa-sample-{number}")
def test_documented_example(number):
    """Pass on the guide's values; xfail only on the exact pinned values."""
    require_binary()
    result = execute_example(number)
    assert result["status"] == "ran", result
    pinned = KNOWN.get(str(number))
    if result["compared"] == result["guide"]:
        if pinned is not None:
            warnings.warn(StaleKnownDifference(
                f"Sample {number} now reproduces the guide; remove it from known-differences.json"))
        return
    if pinned is not None and result["compared"] == pinned["observed"]:
        pytest.xfail(f"Pinned difference from the guide, cause unconfirmed: {json.dumps(result['different'])}")
    pytest.fail(f"Sample {number} matches neither the guide nor its pinned values: "
                f"compared {json.dumps(result['compared'])}, guide {json.dumps(result['guide'])}, "
                f"pinned {json.dumps(pinned['observed']) if pinned else None}")


def test_embedded_source_example():
    """Run SSA's compiled-in sample natively and through its record translation.

    It has no documented numeric baseline, so the check is agreement: the
    native AnypiaTestDoc run and the translated records (also the typed
    fixture) must give byte-identical output with the expected rows.
    """
    require_binary()
    if not SOURCE_BINARY.is_file():
        pytest.skip("build.sh also links work/build/anypiatest, SSA's embedded sample")
    native = WORK / "embedded-source-sample"
    native.mkdir(parents=True, exist_ok=True)
    if (native / "output").exists():
        (native / "output").unlink()
    process = subprocess.run([str(SOURCE_BINARY)], input="", text=True, cwd=native, capture_output=True, timeout=120)
    (native / "stdout.log").write_text(process.stdout)
    (native / "stderr.log").write_text(process.stderr + f"\nEXIT_CODE={process.returncode}\n")
    output = (native / "output").read_text() if (native / "output").exists() else ""
    parsed = parse_output(output)
    expected_rows = expected_beneficiaries(from_dict(TYPED["embedded-source-sample"]))
    translated = run_raw((FIXTURES / "embedded-source-sample.pia").read_text(), BINARY,
                         WORK / "embedded-source-sample-translated", timeout=120, expected=expected_rows)
    report = {"returncode": process.returncode, "documented_numeric_baseline": None,
              "source": "vendor/anypiab/anypiatestdoc.cpp:133-157", "observed": parsed,
              "translated_status": translated["status"],
              "translated_output_identical": translated["raw_output"] == output}
    (native / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    assert process.returncode == 0, report
    assert check_beneficiaries(parsed, expected_rows) == [], report
    assert translated["status"] == "ran", translated
    assert translated["raw_output"] == output, report
