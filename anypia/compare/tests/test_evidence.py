"""Proof obligations at the engine and one-page report boundaries."""

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from test_agreement import compare, host, label
from test_proof import crossover

import wage
from causes import explain
from compare import annotate_uninsured
from faults import EARLY_COLA, UNCHECKED, planted
from people import Person, generate
from pinned import coverage, recompute, run_cases, statutory_aime
from shrink import differences

DAY = date(1990, 1, 1)


def saved(family, index):
    return list(generate(family, index + 1, 230896218))[-1]


@pytest.mark.parametrize("index", [625, 1108, 1841])
def test_full_household(index, tmp_path):
    p = saved("survivor", index)
    row = compare(p, "survivor", tmp_path)
    assert row["ours"] == row["ssa"]
    if index == 1841:
        assert "refusal" in row["full_family"]
        assert label(row) == ("open", None)
    else:
        assert row["full_family"]["ours"] != row["full_family"]["ssa"]
        assert label(row) == ("disagreed", "reindexed")
        amounts = row["full_family"]["exact"]
        amounts["0.paid"] = str(Decimal(amounts["0.paid"]) + Decimal("0.01"))
        assert label(explain(p, row)) == ("open", None)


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
    # The record starts before 1979 without wages. TransGuar.cpp:74–79 gives the guarantee
    # and so does the rebuild. Act §215(a)(4)(B) doesn't.
    p = saved("insured", 552)
    row = compare(p, "insured", tmp_path)
    assert row["methods"] == ["N"]
    assert wage.award(p, row["checks"]["observed_or_inferred"]["aime"])[0] == "N"
    assert label(row) == ("open", None)
    assert "positive pre-1979 wages" in row["checks"]["mismatches"]["proof"]


def test_record_that_starts_in_1979(tmp_path):
    p = Person(date(1922, 1, 1), "female", dict.fromkeys(range(1979, 1990), 5000), *2 * [DAY])
    assert label(compare(p, "retired", tmp_path)) == ("agreed", None)
    with planted("allow 1979 transitional wages", p):
        row = compare(p, "retired", tmp_path)
    assert label(row) == ("open", None)
    assert "Transitional Guarantee" in row["checks"]["mismatches"]["proof"]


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
    p = crossover(amount)
    healthy = compare(p, "recompute", tmp_path)
    assert label(healthy) == (
        ("agreed", None) if amount == 8200 else ("disagreed", "small_increase")
    )
    with planted(EARLY_COLA):
        row = compare(p, "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert "rebuild" in row["checks"]["mismatches"]["proof"]
    gains = [r["annual_ours"][1]["increase"] for r in (healthy, row)]
    assert gains == (["1.00", "0.90"] if amount == 8200 else ["0.90", "1.00"])


def test_penny_changes_aime(tmp_path):
    row = compare(saved("disabled", 1717), "disabled", tmp_path)
    assert row["checks"]["indexed_penny"]["aime"] == [5425, 5426]
    assert label(row) == ("open", None)
    # Each side's average follows from the record. They still differ.
    assert "Different wage-indexed AIMEs" in row["checks"]["mismatches"]["proof"]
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
        "small_increase": "1.00",
    }
    assert label(row) == (("disagreed", "small_increase") if insured else ("not_insured", None))
    if not insured:
        assert row["nonpayable"]["cause"] == "small_increase"
    assert not row["checks"]["mismatches"]
    with planted(EARLY_COLA):
        assert label(compare(p, "recompute", tmp_path)) == ("open", None)


def test_uninsured_threshold_conflict(tmp_path):
    # Our code declines the January 1993 gain that SSA's program accepts, so the
    # January 1994 gains start from different balances.
    wages = [50251, 16653, 23372, 46121, 53989, 62923, 38202, 37953, 500, 500]
    p = Person(
        date(1930, 12, 2),
        "female",
        dict(enumerate(wages, 1984)),
        date(1992, 12, 1),
        date(1994, 1, 1),
    )
    row = compare(p, "recompute", tmp_path)
    assert row["ours"]["insured"] is row["ssa"]["insured"] is False
    assert row["thresholds"] == {"1994": ["1.00", "0.30"]}
    assert label(row) == ("open", None)
    with planted(UNCHECKED):
        assert label(compare(p, "recompute", tmp_path)) == ("not_insured", None)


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


def test_unused_penny_needs_no_switch(tmp_path):
    row = compare(big("retired_family", 195), "retired_family", tmp_path)
    assert row["checks"]["indexed_penny"]["1973"]
    assert label(row) == ("agreed", None)
    assert "trials" not in row
    assert row["ours"] == row["ssa"]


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


def test_waiting_period_from_another_year(tmp_path):
    # Disabled on 15 December, with a waiting period from January. The program works the
    # non-freeze amount out from that January's year (WageIndNonFreeze.cpp:80,117).
    p = list(generate("insured", 132, 0))[-1]
    p = replace(p, onset=date(2000, 12, 15), claim=date(2001, 6, 1))
    row = compare(p, "insured", tmp_path)
    assert row["detail"]["pias"]["Wage-Indexed Formula Non-Freeze (1977 Act)"] != row["ssa"]["pia"]
    assert label(row) == ("open", None)
    assert "non-freeze" in row["checks"]["mismatches"]["proof"]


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
