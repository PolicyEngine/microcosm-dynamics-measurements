"""Regression cases for the comparison rules using the compiled calculator."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import date
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_agreement import label

import adapter
import causes
import evidence
import wage
from causes import explain
from compare import annotate_uninsured
from faults import planted, replay
from people import Claim, Person, distance, from_dict, generate, shift
from pinned import BINARY, COLAS, HERE, PARAMS, QC_AMOUNTS, cases, recompute, run_cases

pytestmark = pytest.mark.skipif(not BINARY.is_file(), reason="requires compiled anypiab")


def check(p, family, directory):
    return explain(p, evidence.run(p, family, directory, "proof"))


BIRTH = date(1922, 1, 2)
EVENT = date(1984, 1, 1)
WAGES = dict.fromkeys(range(1975, 1984), 4000)


def test_fabricated_credits(tmp_path):
    when = date(1988, 1, 1)
    widow = Claim("widow", date(1920, 1, 2), when)
    p = Person(BIRTH, "male", WAGES, when, when, (widow,), EVENT)
    assert label(check(p, "survivor", tmp_path)) == ("agreed", None)
    months = adapter.credit_months

    def bad_months(person):
        return months(replace(person, death=None))

    with (
        patch.object(adapter, "credit_months", bad_months),
        patch.object(causes, "credit_months", bad_months, create=True),
    ):
        row = check(p, "survivor", tmp_path)
    assert (row["ssa"]["0.full"], row["ours"]["0.full"]) == ("139.70", "143.80")
    assert label(row) == ("open", None)


@pytest.mark.parametrize("zeros", range(4))
def test_damaged_recomputation(tmp_path, zeros):
    p = Person(BIRTH, "male", {**WAGES, 1984: 1500}, EVENT, date(1985 + zeros, 1, 1))
    sequence = recompute.recompute_sequence

    def damaged(*args):
        return [
            SimpleNamespace(
                candidate_eligibility_pia=s.candidate_eligibility_pia,
                effective_month=s.effective_month,
                eligibility_pia_in_force=Fraction(int(s.eligibility_pia_in_force)),
            )
            for s in sequence(*args)
        ]

    assert label(check(p, "recompute", tmp_path)) == ("agreed", None)
    with patch.object(recompute, "recompute_sequence", damaged):
        row = check(p, "recompute", tmp_path)
    if not zeros:
        assert (row["ssa"]["pia"], row["ours"]["recomputed"]) == ("132.20", "131.40")
    assert label(row) == ("open", None)


def test_shared_cola_error(tmp_path):
    start = date(1994, 3, 1)
    widow = Claim("widow", date(1934, 3, 2), start)
    p = Person(
        date(1963, 1, 2),
        "male",
        {1988: 10000, 1989: 10000},
        start,
        start,
        (widow,),
        date(1990, 3, 1),
    )
    assert label(check(p, "survivor", tmp_path)) == ("disagreed", "reindexed")
    with patch.dict(COLAS, {1990: 0}):
        row = check(p, "survivor", tmp_path)
    assert (row["ssa"]["pia"], row["ours"]["pia"]) == ("546.20", "518.30")
    assert label(row) == ("open", None)


def crossover(amount):
    earnings = {**dict.fromkeys(range(1989, 1998), 4000), 1998: amount, 1999: 420}
    return Person(date(1937, 1, 2), "male", earnings, date(1999, 1, 1), date(2000, 1, 1))


def test_dollar_under_our_history_only(tmp_path):
    row = check(crossover(7780), "recompute", tmp_path)
    assert row["ours"]["pia"] == row["ours"]["recomputed"]
    assert row["ssa"]["pia"] == "110.50"
    assert label(row) == ("open", None)
    assert row["checks"]["mismatches"]["threshold"] == [2000]
    # Even a simple COLA difference must not pass after a required prefix fails.
    cola = list(generate("recompute", 17, 0))[-1]
    original = check(cola, "recompute", tmp_path)
    assert label(original) == ("disagreed", "original_cola") and original["annual_aimes"]
    partial = dict(original, bucket="open", annual_aimes=[])
    assert label(explain(cola, partial)) == ("open", None)


def test_dollar_under_ssa_history_only(tmp_path):
    with planted("never accept a yearly increase"):
        row = check(crossover(8200), "recompute", tmp_path)
    assert label(row) == ("open", None)


def test_widow_needs_full_insurance(tmp_path):
    when = date(2005, 1, 1)
    widow = Claim("widow", date(1940, 1, 2), when)
    child = Claim("child", date(2000, 1, 2), when)
    p = Person(date(1940, 1, 2), "male", {2003: 4000, 2004: 4000}, when, when, (widow, child), when)
    assert label(check(replace(p, relatives=(child,)), "survivor", tmp_path)) == ("agreed", None)
    row = check(p, "survivor", tmp_path)
    annotate_uninsured(p, row)
    assert label(row) == ("agreed", None)
    assert row["payable_indices"] == [1]
    assert row["nonpayable"]["ssa"]["0.paid"] == row["full_family"]["ssa"]["0.paid"]


def test_prescribed_period():
    gaps = [
        distance(p.death, m.onset)
        for p in generate("survivor", 300, 0)
        for m in p.relatives
        if m.onset
    ]
    assert max(gaps) == 84


def test_wrong_onset_on_disk(tmp_path, monkeypatch):
    p = list(generate("survivor", 133, 436901))[-1]
    original = evidence.ssa_case

    def wrong(p):
        c = original(p)
        return replace(
            c,
            family=tuple(replace(m, onset=shift(m.onset, -12)) if m.onset else m for m in c.family),
        )

    monkeypatch.setattr(evidence, "ssa_case", wrong)
    row = check(p, "survivor", tmp_path)
    assert label(row) == ("open", None)
    assert "input" in row["checks"]["mismatches"]


def test_pre1951():
    p = Person(BIRTH, "male", {**WAGES, 1950: 4000}, EVENT, EVENT)
    with pytest.raises(ValueError, match="1951"):
        adapter.ssa_case(p)
    with pytest.raises(ValueError, match="1951"):
        adapter.insurance(p)


def test_vendor_tables():
    differences = {}
    for name, source, ours in [
        ("nawi", wage.NAWI, PARAMS.nawi),
        ("taxable", wage.BASE, {y: PARAMS.wage_base_for(y) for y in wage.BASE}),
        ("cola", wage.COLAS, COLAS),
        ("quarters", wage.QC, QC_AMOUNTS),
    ]:
        for y in range(max(min(source), min(ours)), min(max(source), max(ours)) + 1):
            if source.get(y) != Fraction(str(ours[y])):
                differences[name, y] = source.get(y), ours[y]
    assert differences == {("cola", 1999): (Fraction("2.4"), Fraction("2.5"))}


def test_four_increases_and_zero_year(tmp_path):
    start = date(2007, 1, 1)
    wages = {
        **dict.fromkeys(range(1997, 2006), 4000),
        2006: 8200,
        **dict.fromkeys(range(2007, 2011), 420),
    }
    p = Person(date(1945, 1, 2), "male", wages, start, date(2011, 1, 1))
    healthy = check(p, "recompute", tmp_path)
    assert label(healthy) == ("disagreed", "small_increase")
    assert healthy["annual_ours"][1]["recomputed"] != healthy["annual_ssa"][1]["amounts"]["pia"]
    assert healthy["annual_aimes"] == [[2007 + i, 118 + i] for i in range(5)]
    with planted("never accept a yearly increase"):
        row = check(p, "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert row["annual_aimes"] == [[2007 + i, 118 + i] for i in range(5)]
    gains = []
    balance = 118
    for y, a in row["annual_aimes"][1:]:
        new, old = (wage.ordinary(p, 2007, b, through=y)[0] for b in (a, balance))
        gains.append(new - old)
        if new - old >= 1:
            balance = a
    assert gains == [Fraction("0.90"), 2, 1, 1]
    # A year without earnings cannot revive the rejected first gain.
    carried = replace(
        p, earnings={y: a for y, a in wages.items() if y < 2008}, benefit=date(2009, 1, 1)
    )
    row = check(carried, "recompute", tmp_path)
    assert row["annual_aimes"] == [[2007, 118], [2008, 119], [2009, 119]]
    assert row["annual_ours"][-1]["recomputed"] == row["annual_ours"][-1]["previous"]
    assert row["thresholds"] == {"2009": ["1.00", "0.00"]}
    assert label(row) == ("open", None)

    # If both gains stay below $1, the trial keeps its accepted base through
    # the empty year and the minimum alone explains the difference.
    small = from_dict(json.loads((HERE / "smallest/small_increase.json").read_text())["person"])
    row = check(replace(small, benefit=date(1999, 1, 1)), "recompute", tmp_path)
    assert label(row) == ("disagreed", "small_increase")
    trial = row["annual_trials"]["small_increase"]
    assert trial[-1]["base"] == trial[-2]["base"] != row["annual_ours"][-1]["base"]
    assert trial[-1]["recomputed"] == trial[-1]["previous"] == row["ssa"]["pia"]


@pytest.mark.parametrize("cause", ["no_inheritance", "original_cola+no_inheritance"])
def test_omitting_credits_cannot_hide_in_agreement_or_another_cause(cause, tmp_path):
    p = from_dict(json.loads((HERE / f"smallest/{cause}.json").read_text())["person"])
    with planted("omit delayed credits"):
        row = check(p, "survivor", tmp_path)
    assert label(row) == ("open", None)


def test_reindexing_shrinks_the_childrens_shares(tmp_path):
    p = list(generate("survivor", 98, 0))[-1]
    row = evidence.run(p, "survivor", tmp_path, "proof")
    assert row["methods"] == ["W", "L", "L", "L", "L"]
    assert row["ssa"]["1.paid"] != row["ours"]["1.paid"]
    assert label(explain(p, deepcopy(row))) == ("disagreed", "reindexed")
    # Every payment must follow from the printed full benefits, and the
    # children's full benefits, the PIA and the maximum must still match ours.
    for key, step in [
        ("0.paid", 1),
        ("1.paid", 1),
        ("4.paid", -1),
        ("0.full", 50),
        ("1.full", Fraction(1, 10)),
        ("pia", Fraction(1, 10)),
        ("maximum", 5),
    ]:
        changed = deepcopy(row)
        changed["ssa"][key] = wage.money(Fraction(row["ssa"][key]) + step)
        assert label(explain(p, changed)) == ("open", None), key
    for fault in ("PIA minus a dime", "round paid dollars up", "omit delayed credits"):
        with planted(fault):
            faulty = check(p, "survivor", tmp_path)
        if faulty["ours"] != row["ours"]:
            assert label(faulty) == ("open", None), fault


def test_special_minimum_grid_and_coverage(tmp_path):
    p = list(generate("retired", 43, 0))[-1]
    row = evidence.run(p, "retired", tmp_path, "proof")
    assert label(explain(p, row.copy())) == ("disagreed", "special_minimum")
    for key, amount in [("pia", "492.51"), ("maximum", "739.31"), ("worker", "394.10")]:
        assert label(explain(p, dict(row, ssa={**row["ssa"], key: amount}))) == ("open", None)
    short = replace(p, earnings=dict.fromkeys(range(1970, 1980), 12000))
    assert label(explain(short, row)) == ("open", None)


def test_evidence_survives_false_agreement(tmp_path):
    p = from_dict(json.loads((HERE / "smallest/small_increase.json").read_text())["person"])
    healthy = check(p, "recompute", tmp_path)
    with patch.object(adapter, "recomputed", return_value=Fraction(healthy["ssa"]["pia"])):
        faulty = check(p, "recompute", tmp_path)
    assert faulty["ours"] == faulty["ssa"]
    assert label(faulty) == ("open", None)
    assert faulty["annual_aimes"] == healthy["annual_aimes"]
    with patch.object(evidence, "run", wraps=evidence.run) as fresh:
        assert replay(p, healthy, "engine", "accept every positive gain", tmp_path) == "open"
        fresh.assert_called_once()
    assert label(explain(p, dict(faulty, bucket="agreed", annual_aimes=[]))) == ("open", None)


@pytest.mark.parametrize(("amount", "due"), [(7780, "113.50"), (8200, "115.50")])
def test_july_preserves_january_decision(tmp_path, amount, due):
    p = replace(crossover(amount), benefit=date(2001, 7, 1))
    row = check(p, "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert row["checks"]["mismatches"]["threshold"][0] == 2000
    assert row["trials"]["original_cola"]["ours"]["recomputed"] == due
    assert evidence.rebuild(p, row, ["small_increase"])["recomputed"] == due


def test_full_insurance_independent_of_combined_flag(tmp_path, monkeypatch):
    p = list(generate("survivor", 28, 7))[-1]
    row = check(p, "survivor", tmp_path)
    assert label(row) == ("agreed", None)
    assert row["payable_indices"] == [1, 2, 3]
    monkeypatch.setattr(
        evidence,
        "insurance_status",
        lambda p: ({"fully": True, "currently": True}, row["quarters"]),
    )
    assert label(check(p, "survivor", tmp_path)) == ("open", None)
    annotate_uninsured(p, row)
    assert [m["requires_fully"] for m in row["relatives"]] == [True, False, False, False]
    assert "1.paid" not in row["nonpayable"]["ssa"]


@pytest.mark.parametrize(
    ("name", "key", "step"),
    [
        ("special_minimum", "worker", 7),
        ("special_minimum", "maximum", Fraction(1, 10)),
        ("transitional", "worker", 7),
        ("reindexed", "0.full", Fraction(1, 10)),
    ],
)
def test_winning_method_does_not_exempt_amounts(tmp_path, name, key, step):
    if name == "transitional":
        p = list(generate("retired", 2, 7))[-1]
    else:
        p = from_dict(json.loads((HERE / f"smallest/{name}.json").read_text())["person"])
    family = "survivor" if p.death else "retired"
    row = evidence.run(p, family, tmp_path, "amounts")
    assert label(explain(p, deepcopy(row))) == ("disagreed", name)
    row["ssa"][key] = wage.money(Fraction(row["ssa"][key]) + step)
    assert label(explain(p, row)) == ("open", None)


def test_mutated_translation_cannot_change_facts(tmp_path, monkeypatch):
    p = list(generate("retired", 38, 7))[-1]
    original = deepcopy(p)

    def move_last(person):
        last = max(person.earnings)
        person.earnings[last - 1] = person.earnings.pop(last)
        return adapter.ssa_case(person)

    monkeypatch.setattr(evidence, "ssa_case", move_last)
    assert label(check(p, "retired", tmp_path)) == ("open", None)
    assert p == original


def test_exact_file_before_refusal(tmp_path, monkeypatch):
    from checks import input_matches

    p = next(generate("insured", 1, 7))
    text = cases.dumps(adapter.ssa_case(p))
    lines = text.splitlines(keepends=True)
    for bad in (text[:-1], text + "\n", text.replace("\n", "\r\n"), "".join(reversed(lines))):
        assert not input_matches(p, bad)

    def refuse(case, binary, directory, run_id):
        run_cases.start_run(directory, run_id)
        (directory / "case.pia").write_bytes(text.replace("\n22", "\r22").encode())
        return {"run_id": run_id, "status": "refused", "raw_output": "", "messages": []}

    monkeypatch.setattr(run_cases, "run_case", refuse)
    assert label(check(p, "insured", tmp_path)) == ("open", None)


@pytest.mark.parametrize("offset", [30, 38])
def test_printed_recomputation_amounts(tmp_path, offset, monkeypatch):
    p = next(generate("recompute", 1, 81))
    assert label(check(p, "recompute", tmp_path)) == ("agreed", None)
    read = run_cases.read_artifact

    def altered(path, rid):
        text = read(path, rid)
        if path == tmp_path / "output":
            value = Fraction(text[offset : offset + 8]) + 7
            return text[:offset] + wage.money(value).rjust(8) + text[offset + 8 :]
        return text

    monkeypatch.setattr(run_cases, "read_artifact", altered)
    assert label(check(p, "recompute", tmp_path)) == ("open", None)
