import json
from dataclasses import replace
from datetime import date

import pytest
from test_agreement import label

import compare
from adapter import calculate, ssa_case
from causes import explain
from evidence import classify, printed, rebuild, run
from faults import FAULTS, LATE_START, mutated, planted
from people import FAMILIES, Claim, Person, from_dict, generate
from pinned import BINARY, HERE, cases, run_cases
from shrink import shrink
from wage import ordinary

needs_ssa = pytest.mark.skipif(
    not BINARY.is_file(), reason="source-built anypia/work/build/anypiab missing"
)


def test_strict_money_and_scope():
    p = next(generate("retired", 1, 7))
    row = {
        "bucket": "open",
        "family": "retired",
        "methods": ["L"],
        "checks": {"eligibility": 1983},
        "ssa": {"insured": True, "pia": "1.00"},
        "ours": {"insured": True, "pia": "1.01"},
    }
    row["wage_only"] = dict(row["ours"])
    assert label(explain(p, row)) == ("open", None)
    row["methods"] = ["C"]
    row["wage_only"]["worker"] = "0.00"
    assert label(explain(p, row)) == ("open", None)
    del row["wage_only"]["worker"]
    # Even a matching saved wage_only cannot stand in for evidence.
    assert label(explain(p, row)) == ("open", None)
    assert row["ssa"]["pia"] == "1.00"


def test_family_method_codes_alone_do_not_prove_eligibility():
    p = next(generate("survivor", 1, 7))
    amounts = {"insured": True, "0.full": "516.50", "1.full": "516.50"}
    row = {
        "bucket": "open",
        "family": "survivor",
        "methods": ["C", "W"],
        "checks": {"eligibility": 2000},
        "ssa": {"insured": True, "0.full": "519.40", "1.full": "529.20"},
        "ours": dict(amounts),
        "wage_only": dict(amounts),
    }
    for methods in (["C", "W"], ["C", "L"], ["L", "W"]):
        assert label(explain(p, {**row, "methods": methods})) == ("open", None)
    # A method no switch covers leaves the whole family open.
    assert label(explain(p, {**row, "methods": ["C", "W", "?"]})) == ("open", None)


@needs_ssa
def test_pair_requires_both_switches(tmp_path):
    saved = json.loads((HERE / "smallest/small_increase+transitional.json").read_text())
    p = from_dict(saved["person"])
    row = explain(p, run(p, "recompute", tmp_path, "pair"))
    assert label(row) == ("disagreed", "small_increase+transitional")
    for key in ("small_increase", "transitional"):
        assert row["trials"][key]["ours"] != row["trials"][key]["ssa"]
    both = row["trials"][row["cause"]]
    assert both["ours"] == both["ssa"]


@needs_ssa
def test_small_increase_at_paid_rate(tmp_path):
    wages = [10000, 10000, 30000, 20000, 40000, 30000, 50000, 10000, 10000, 30000]
    p = Person(
        date(1930, 1, 2),
        "female",
        {**dict(enumerate(wages, 1985)), 1999: 500},
        date(1996, 1, 1),
        date(2000, 5, 1),
    )
    row = run(p, "recompute", tmp_path, "small")
    assert row["ssa"]["pia"] == "506.20"
    assert label(explain(p, row)) == ("disagreed", "small_increase")
    assert list(row["trials"]) == ["small_increase"]
    assert row["trials"][row["cause"]]["ours"] == row["ssa"]
    assert row["ours"]["recomputed"] == "505.80"


@needs_ssa
def test_dollar_rule_explains_only_increases_under_a_dollar(tmp_path):
    saved = json.loads((HERE / "smallest/small_increase.json").read_text())
    small = from_dict(saved["person"])
    row = explain(small, run(small, "recompute", tmp_path, "small"))
    assert label(row) == ("disagreed", "small_increase")
    assert row["annual_aimes"]
    # No eligible January proof survives deleting the initial balance.
    partial = dict(row, bucket="open", annual_aimes=row["annual_aimes"][1:])
    assert label(explain(small, partial)) == ("open", None)
    for p in generate("recompute", 60, 11):
        healthy = calculate(p, "recompute")
        with planted("never accept a yearly increase"):
            damaged = calculate(p, "recompute")
            if float(healthy["recomputed"]) - float(damaged["recomputed"]) >= 1:
                row = run(p, "recompute", tmp_path, "large")
                assert row["ours"] != row["ssa"]
                assert label(explain(p, row)) == ("open", None)
                break
    else:
        pytest.fail("no larger increase in sample")
    assert calculate(p, "recompute") == healthy


def test_missing_detail_cannot_establish_scope():
    p = next(generate("retired", 1, 6))
    assert rebuild(p, {"family": "retired", "checks": {"observed_or_inferred": {}}}) is None
    assert ordinary(p, 1983, 0) == (0, 0)


def test_shrink_keeps_cause():
    p = next(generate("retired_family", 1, 143))
    start = {"family": "retired_family", "bucket": "disagreed", "cause": "first"}

    def compare_candidate(candidate, family):
        assert family == start["family"]
        if len(candidate.earnings) < 2:
            return {**start, "cause": "other"}
        return start

    person, result, tried = shrink(p, start, compare_candidate)
    assert label(result) == ("disagreed", "first") and tried > 0
    assert not person.relatives and len(person.earnings) == 2


def test_pin_and_mutations_are_isolated():
    p = next(generate("retired", 1, 6))
    before = calculate(p, "retired")
    assert len(FAULTS) >= 10
    assert {kind for kind, _, _ in FAULTS} == {
        "adapter",
        "parsed",
        "parameter",
        "engine",
        "rebuild",
    }
    assert mutated(p, "retired", "AIME plus one") != before
    assert calculate(p, "retired") == before


def test_summary_rejects_missing_mixed_and_unknown():
    person = next(generate("retired", 1, 6))
    record = {"status": "refused", "run_id": "old", "bucket": "refused_ssa"}
    assert compare.summarize([(person, record)], 1, "old")["refused_ssa"] == 1
    with pytest.raises(ValueError, match="mismatched"):
        compare.summarize([(person, record)], 1, "new")
    with pytest.raises(AssertionError):
        compare.summarize([], 1, "old")
    with pytest.raises(AssertionError):
        compare.summarize([(person, {**record, "bucket": "unknown"})], 1, "old")


def test_stale_outputs_invalidated(tmp_path, monkeypatch):
    previous = run_cases.start_run(tmp_path)
    for filename in ("results.json", "summary.json"):
        (tmp_path / filename).write_text("old")
    monkeypatch.setattr(compare, "BINARY", tmp_path / "missing")
    with pytest.raises(FileNotFoundError):
        compare.compare(["insured"], 1, 1, 1, tmp_path)
    assert run_cases.current_run_id(tmp_path) != previous
    assert not list(tmp_path.glob("*.json"))


def test_worker_limit():
    with pytest.raises(SystemExit):
        compare.main(["--workers", "5"])


@needs_ssa
@pytest.mark.parametrize("family", FAMILIES)
def test_binary_and_details(family, tmp_path):
    p = next(generate(family, 1, 81))
    directory = tmp_path / "case"
    old = run_cases.start_run(directory)
    for filename in ("output", "details.out"):
        (directory / filename).write_text("stale")
    row = run(p, family, directory, "fresh")
    assert row["status"] == "ran" and row["run_id"] == "fresh"
    parsed = cases.parse_output(row["raw_output"])
    assert printed(parsed, family) == {k: v for k, v in row["ssa"].items() if k != "insured"}
    assert not cases.check_beneficiaries(parsed, cases.expected_beneficiaries(ssa_case(p)))
    assert not row["checks"]["mismatches"]
    assert row["checks"]["indexed_years"]
    with pytest.raises(ValueError, match="Wrong run"):
        run_cases.read_artifact(directory / "details.out", old)


@needs_ssa
def test_1999_increase_changes_in_july_2001(tmp_path):
    wages = {y: 20000 + 500 * (y - 1956) for y in range(1956, 1994)}
    causes = {}
    for month in (5, 6, 7, 8):
        p = Person(date(1934, 3, 10), "male", wages, date(1999, 3, 1), date(2001, month, 1))
        row = explain(p, run(p, "retired", tmp_path, "july"))
        causes[month] = label(row)
        assert row["ours"] == row["ssa"]
        assert row["ours"]["pia"] == ("1328.60" if month < 7 else "1329.90")
    assert causes == dict.fromkeys((5, 6, 7, 8), ("agreed", None))


@needs_ssa
@pytest.mark.parametrize(
    ("month", "paid", "delayed"),
    [
        (date(1999, 11, 1), ("1253.70", "2193.10"), None),
        # 1,253.70 rises by 2.4 percent, or by 2.5 percent if the paid rate starts late.
        (date(1999, 12, 1), ("1283.70", "2245.70"), ("1285.00", "2247.90")),
        (date(2000, 1, 1), ("1283.70", "2245.70"), None),
    ],
)
def test_1999_increase_starts_in_december_1999(tmp_path, month, paid, delayed):
    wages = {y: 20000 + 500 * (y - 1956) for y in range(1956, 1994)}
    p = Person(date(1934, 3, 10), "male", wages, date(1999, 3, 1), month)
    row = explain(p, run(p, "retired", tmp_path, "december"))
    assert label(row) == ("agreed", None)
    assert (row["ours"]["pia"], row["ours"]["maximum"]) == paid
    with planted(LATE_START):
        row = explain(p, run(p, "retired", tmp_path, "december"))
    assert (row["ours"]["pia"], row["ours"]["maximum"]) == (delayed or paid)
    assert label(row) == (("open", None) if delayed else ("agreed", None))


@needs_ssa
def test_replay(tmp_path):
    output = tmp_path / "results.json"

    def run_again(workers):
        compare.compare(["insured"], 3, 9, workers, output)
        rid = run_cases.current_run_id(tmp_path)
        summary = json.loads((tmp_path / "summary.json").read_text())
        assert summary["run_id"] == rid
        return rid, output.read_text().replace(rid, "")

    first, a = run_again(1)
    second, b = run_again(2)
    assert first != second and a == b


def test_insurance_and_refusal_precedence():
    assert classify({"insured": False}, {"insured": False}) == "not_insured"
    assert classify({"insured": True}, {"insured": False}, True) == "open"
    assert classify({}, {"insured": False}, True) == "refused_ours"
    assert classify({"insured": True}, {"insured": True}, True) == "refused_ours"
    assert classify({"insured": True, "pia": "1.00"}, {"insured": True, "pia": "1.01"}) == "open"


def test_uninsured_nonpayable():
    p = next(generate("retired", 1, 8))
    row = {
        "bucket": "not_insured",
        "fingerprint": p.fingerprint(),
        "family": "retired",
        "methods": ["L"],
        "checks": {"eligibility": 1983},
        "ssa": {"insured": False, "pia": "500.00"},
        "ours": {"insured": False, "pia": "500.01"},
    }
    compare.annotate_uninsured(p, row)
    assert label(row) == ("open", None)
    assert row["differences"] == ["pia"]
    assert row["nonpayable"] == {"differences": ["pia"], "cause": "open", "trials": {}}


def test_uninsured_earlier_full_rate():
    p = next(generate("retired_family", 1, 8))
    row = {
        "bucket": "not_insured",
        "family": "retired_family",
        "ssa": {"insured": False, "0.full": "539.00"},
        "ours": {"insured": False, "0.full": "539.00"},
        "annual_ssa": [{"date": "2018-12-01", "amounts": {"0.full": "538.50"}}],
        "annual_ours": [{"0.full": "538.30"}],
    }
    compare.annotate_uninsured(p, row)
    assert label(row) == ("open", None)
    assert row["differences"] == ["2018-12-01.0.full"]


@needs_ssa
@pytest.mark.parametrize("path", sorted((HERE / "smallest").glob("*.json")), ids=lambda p: p.stem)
def test_witness(path, tmp_path):
    saved = run_cases.require_run(
        json.loads(path.read_text()), run_cases.current_run_id(path.parent)
    )
    assert all(limit in saved["limits"] for limit in compare.RUN_LIMITS)
    person = from_dict(saved["person"])
    row = explain(person, run(person, saved["family"], tmp_path, "replay"))
    for k in ("ssa", "ours", "raw_output", "checks", "wage_only"):
        assert row[k] == saved[k]
    assert row["trials"] == saved["trials"]
    assert row["bucket"] == saved["bucket"]
    assert row.get("cause") == saved.get("cause")
    if row["bucket"] == "disagreed":
        assert path.stem == row["cause"]


@needs_ssa
def test_reindexed_widow_requires_full_insurance(tmp_path):
    day = date(2000, 2, 1)
    widow = Claim("widow", date(1940, 2, 2), day)
    person = Person(
        date(1931, 1, 2), "female", {1989: 50000, 1990: 60000}, day, day, (widow,), date(1992, 2, 1)
    )
    row = explain(person, run(person, "survivor", tmp_path, "current"))
    assert label(row) == ("currently_only_widow", None)
    assert row["insurance"] == {"fully": False, "currently": True}
    assert row["nonpayable"]["cause"] == "reindexed"
    assert row["nonpayable"]["ours"]["0.paid"] == "193.00"
    assert row["nonpayable"]["ssa"]["0.paid"] == "195.00"
    wages = {**person.earnings, **dict.fromkeys(range(1981, 1989), 2200)}
    person = replace(person, earnings=wages)
    row = explain(person, run(person, "survivor", tmp_path, "fully"))
    assert row["insurance"]["fully"]
    assert label(row) == ("disagreed", "reindexed")
    for trial in row["trials"].values():
        for key in ("pia", "maximum"):
            assert trial["ssa"][key] == row["ssa"][key]


def test_wage_imports_only_standard_library():
    import ast
    import sys
    from pathlib import Path

    import wage

    tree = ast.parse(Path(wage.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module.split(".")[0] in sys.stdlib_module_names
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] in sys.stdlib_module_names for alias in node.names)
