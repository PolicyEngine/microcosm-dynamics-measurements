"""Proof obligations at the engine and one-page report boundaries."""

import re
from dataclasses import replace
from datetime import date
from unittest.mock import patch

import pytest
from test_agreement import compare, host, label
from test_proof import crossover

from causes import explain
from compare import annotate_uninsured
from faults import planted
from people import Person, generate
from pinned import coverage, recompute, run_cases, statutory_aime
from shrink import differences


def saved(family, index):
    return list(generate(family, index + 1, 230896218))[-1]


@pytest.mark.parametrize("index", [625, 1108, 1841])
def test_full_household(index, tmp_path):
    row = compare(saved("survivor", index), "survivor", tmp_path)
    assert row["ours"] == row["ssa"]
    if index == 1841:
        assert "refusal" in row["full_family"]
        assert label(row) == ("open", None)
    else:
        assert row["full_family"]["ours"] != row["full_family"]["ssa"]
        assert label(row) == ("disagreed", "reindexed")


def test_cutoff_refusal(tmp_path):
    p = saved("survivor", 107)
    with planted("omit age in historical cutoff", p):
        row = compare(p, "survivor", tmp_path)
    assert "refusal" in row["full_family"]
    assert label(row) == ("open", None)


@pytest.mark.parametrize("table", [True, False])
def test_ranking_history(tmp_path, table):
    p = host("survivor", 1131)
    name = "adapter wage index plus one cent" if table else "truncate indexed years before ranking"
    with planted(name, p):
        row = compare(p, "survivor", tmp_path)
    assert row["ours"] == row["ssa"]
    assert label(row) == ("open", None)


@pytest.mark.parametrize("constructed", [True, False])
def test_credit_search(tmp_path, constructed):
    p = list(generate("retired", 210, 0))[-1]
    if constructed:
        day = date(2013, 5, 1)
        p = Person(date(1945, 1, 2), "male", dict.fromkeys(range(1980, 2013), 30000), day, day)
    with planted("omit first quarter in credit search", p):
        row = compare(p, "retired", tmp_path)
    assert label(row) == ("open", None)
    assert "quarter" in str(row["checks"]["mismatches"]).lower()


def test_later_quarter_search(tmp_path):
    day = date(2011, 7, 1)
    p = Person(date(1943, 1, 2), "male", dict.fromkeys(range(2001, 2011), 20000), day, day)
    status = coverage.insured_status

    def omit(worker, years, when, **kwargs):
        if when == date(2010, 1, 1):
            years = {**years, 2010: years[1999]}
        return status(worker, years, when, **kwargs)

    with patch.object(coverage, "insured_status", omit):
        row = compare(p, "retired", tmp_path)
    assert label(row) == ("open", None)
    assert "2010-01-01" in str(row["checks"]["mismatches"])


def test_no_ranking_returned(tmp_path):
    p = host("survivor", 778)
    with patch.object(statutory_aime, "aime", return_value=4229):
        row = compare(p, "survivor", tmp_path)
    assert row["ours"] == row["ssa"]
    assert label(row) == ("open", None)
    assert "Missing engine indexed history" in str(row["checks"]["mismatches"])


def test_positive_wages(tmp_path):
    p = saved("insured", 552)
    with planted("allow 1979 transitional wages", p):
        row = compare(p, "insured", tmp_path)
    assert label(row) == ("open", None)
    assert "positive" in str(row["checks"]["mismatches"]) and "1979" in str(row["checks"])


def test_losing_minimum(tmp_path):
    p = next(generate("retired", 1, 0))
    with planted("lose one minimum year", p):
        row = compare(p, "retired", tmp_path)
    assert row["ours"] == row["ssa"]
    assert label(row) == ("open", None)


@pytest.mark.parametrize(
    "field", ["Dividend:", "Non-Freeze (1977 Act) PIA:", "Transitional Guarantee (1977 Act) PIA:"]
)
def test_printed_alternatives(field, tmp_path):
    family = "retired" if field.startswith("Transitional") else "disabled"
    p = list(generate(family, 1 if family == "retired" else 5, 0))[-1]
    read = run_cases.read_artifact

    def change(path, rid):
        text = read(path, rid)
        if path.name == "details.out":
            text = re.sub("(" + re.escape(field) + r" +)[0-9.,]+", r"\g<1>0.10", text, count=1)
        return text

    with patch.object(run_cases, "read_artifact", change):
        row = compare(p, family, tmp_path)
    assert label(row) == ("open", None)
    assert field.split()[0].rstrip(":").lower() in str(row["checks"]["mismatches"]).lower()


@pytest.mark.parametrize("amount", [7780, 7790, 7800, 8200])
def test_threshold_before_success(amount, tmp_path):
    row = compare(crossover(amount), "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert row["checks"]["mismatches"]["threshold"] == [2000]
    assert "original_cola+small_increase" in row["trials"]
    assert row["thresholds"]["2000"] in (["0.90", "1.00"], ["1.00", "0.90"])


def test_penny_changes_aime(tmp_path):
    row = compare(saved("disabled", 1717), "disabled", tmp_path)
    assert row["checks"]["indexed_penny"]["aime"] == [5425, 5426]
    assert label(row) == ("open", None)
    assert not row["trials"]
    assert {"pia", "maximum", "2017-01-01.pia", "2017-01-01.maximum"} <= set(differences(row))
    assert row["exact"]["worker"] == "2193.40"
    assert row["annual_ssa"][-1]["detail"]["worker_exact"] == "2193.50"
    assert "pre-dollar auxiliary" in " ".join(row["limits"])


def big(family, index):
    return list(generate(family, index + 1, 520317407))[-1]


def test_threshold_on_trial_balance(tmp_path):
    row = compare(big("recompute", 587), "recompute", tmp_path)
    assert row["annual_ours"][3]["increase"] == "1.10"
    assert row["annual_trials"]["small_increase"][3]["increase"] == "0.80"
    assert label(row) == ("open", None)
    assert row["checks"]["mismatches"]["threshold"] == [2012]


@pytest.mark.parametrize("insured", [True, False])
def test_threshold_on_single_rule_path(tmp_path, insured):
    wages = {**dict.fromkeys(range(1988, 1997), 4000), 1997: 9840, 1998: 420, 1999: 420}
    if not insured:
        wages[1997] += wages.pop(1996)
    p = Person(date(1936, 1, 2), "male", wages, date(1998, 1, 1), date(2000, 1, 1))
    row = compare(p, "recompute", tmp_path)
    assert row["ours"]["insured"] == row["ssa"]["insured"] == insured
    assert row["annual_ours"][-1]["increase"] == "1.90"
    assert {k: path[-1]["increase"] for k, path in row["annual_trials"].items()} == {
        "original_cola": "1.90",
        "small_increase": "0.90",
        "original_cola+small_increase": "1.00",
    }
    assert label(row) == ("open", None)
    assert row["thresholds"] == {"2000": ["1.90", "0.90"]}


@pytest.mark.parametrize("late", [0, 1500])
def test_uninsured_dated_amounts(tmp_path, late):
    p = big("retired_family", 478)
    if late:
        p = replace(p, earnings={**p.earnings, 2018: late})
    row = compare(p, "retired_family", tmp_path)
    assert row["ours"]["insured"] is row["ssa"]["insured"] is False
    assert (row["ours"] == row["ssa"]) == bool(late)
    dates = ["2018-12-01."] if late else ["2018-12-01.", "2019-01-01.", ""]
    fields = ("pia", "maximum", "0.full", "worker_exact")
    assert set(differences(row)) == {d + k for d in dates for k in fields}
    assert label(row) == ("open", None)


@pytest.fixture
def uninsured_worker(tmp_path):
    p = list(generate("disabled", 46, 41))[-1]
    row = compare(p, "disabled", tmp_path)
    assert label(row) == ("not_insured", None)
    assert differences(row) == []
    return p, row


def test_exact_worker_differences(uninsured_worker):
    p, row = uninsured_worker
    row["annual_ours"][0]["exact"]["worker"] = "978.60"
    row["detail"]["worker_exact"] = "995.00"
    assert differences(row) == ["2014-08-01.worker_exact", "worker_exact"]
    annotate_uninsured(p, row)
    assert label(row) == ("open", None)


@pytest.mark.parametrize("side", ["ours", "ssa"])
def test_uninsured_exact_worker_opens(uninsured_worker, side):
    p, row = uninsured_worker
    ours = row["annual_ours"][0]["exact"]
    ssa = row["annual_ssa"][0]["detail"]
    assert ours["worker"] == ssa["worker_exact"] == "978.50"
    if side == "ours":
        ours["worker"] = "978.60"
    else:
        ssa["worker_exact"] = "978.40"
    assert label(explain(p, row)) == ("open", None)


def test_unused_penny_needs_only_cola(tmp_path):
    row = compare(big("retired_family", 195), "retired_family", tmp_path)
    assert row["checks"]["indexed_penny"]["1973"]
    assert label(row) == ("disagreed", "original_cola")
    assert list(row["trials"]) == ["original_cola"]
    assert row["trials"]["original_cola"]["ours"] == row["ssa"]


@pytest.mark.parametrize("at_first", [False, True])
def test_nonfreeze_waiting_period(tmp_path, at_first):
    p = list(generate("insured", 132, 0))[-1]
    if at_first:
        p = replace(p, onset=date(2001, 6, 1), claim=date(2001, 11, 1))
    row = compare(p, "insured", tmp_path)
    name = "Wage-Indexed Formula Non-Freeze (1977 Act)"
    assert row["insurance"]["disability"]
    assert (name in row["detail"]["pias"]) == at_first
    assert label(row) == ("agreed", None)
    if at_first:
        del row["detail"]["pias"][name]
    else:
        row["detail"]["pias"][name] = row["ssa"]["pia"]
    assert label(explain(p, row)) == ("open", None)


def test_small_increase_keeps_earnings_decision(tmp_path):
    p = big("recompute", 587)
    p = replace(
        p, benefit=date(2011, 1, 1), earnings={y: a for y, a in p.earnings.items() if y <= 2010}
    )
    assert label(compare(p, "recompute", tmp_path)) == ("disagreed", "small_increase")
    decision = recompute._recomputation_decision_validated

    def deny_small(previous, candidate, **kwargs):
        if candidate - previous < 1:
            kwargs["has_earnings"] = False
        return decision(previous, candidate, **kwargs)

    with patch.object(recompute, "_recomputation_decision_validated", deny_small):
        row = compare(p, "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert row["trials"]["small_increase"]["ours"] == row["ours"]
    assert row["annual_trials"]["small_increase"] == row["annual_ours"]
