"""Regression cases for the comparison rules using the compiled calculator."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import date
from fractions import Fraction
from math import floor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_agreement import label

import adapter
import causes
import checks
import evidence
import wage
from causes import explain
from compare import annotate_uninsured
from faults import EARLY_COLA, LATE_COLA, planted, replay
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
    p = crossover(7780)
    with planted(EARLY_COLA):
        row = check(p, "recompute", tmp_path)
    assert row["ours"]["pia"] == row["ours"]["recomputed"]
    assert row["ssa"]["pia"] == "110.50"
    assert label(row) == ("open", None)
    assert row["annual_ours"][1]["increase"] == "1.00"
    assert "rebuild" in row["checks"]["mismatches"]["proof"]
    original = check(p, "recompute", tmp_path)
    assert label(original) == ("disagreed", "small_increase") and original["annual_aimes"]
    partial = dict(original, bucket="open", annual_aimes=[])
    assert label(explain(p, partial)) == ("open", None)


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


@pytest.mark.parametrize("cause", ["no_inheritance", "no_inheritance+special_minimum"])
def test_omitting_credits_cannot_hide_in_agreement_or_another_cause(cause, tmp_path):
    if cause == "no_inheritance":
        p = from_dict(json.loads((HERE / f"smallest/{cause}.json").read_text())["person"])
    else:
        p = list(generate("survivor", 101, 0))[-1]
    assert label(check(p, "survivor", tmp_path)) == ("disagreed", cause)
    with planted("omit delayed credits"):
        row = check(p, "survivor", tmp_path)
    assert label(row) == ("open", None)


def test_disabled_widow_inherits_credits(tmp_path):
    # The worker reaches 40 credits in October 1997 and dies in June 1998, which
    # earns eight months of delayed credits at 5 percent a year.
    wages = [5000, 50000, 30000, 50000, 30000, 10000, 40000, 9000, 2900, 30000]
    start = date(1999, 6, 1)
    p = Person(
        date(1932, 1, 2),
        "female",
        dict(enumerate(wages, 1988)),
        start,
        date(1999, 12, 1),
        (Claim("disabled_widow", date(1945, 6, 1), start, date(1998, 10, 1)),),
        date(1998, 6, 1),
    )
    row = check(p, "survivor", tmp_path)
    assert adapter.credit_months(p) == 8
    assert label(row) == ("disagreed", "no_inheritance")
    assert (row["ours"]["0.full"], row["ours"]["0.paid"]) == ("532.40", "380.00")
    assert (row["ssa"]["0.full"], row["ssa"]["0.paid"]) == ("515.30", "368.00")
    with planted("omit credits for disabled widows"):
        row = check(p, "survivor", tmp_path)
    assert row["ours"] == row["ssa"]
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
    assert label(row) == (("disagreed", "small_increase") if amount == 7780 else ("agreed", None))
    assert row["annual_ours"][1]["increase"] == ("0.90" if amount == 7780 else "1.00")
    assert row["ours"]["recomputed"] == due
    assert evidence.rebuild(p, row, ["small_increase"])["recomputed"] == due
    for fault in (EARLY_COLA, LATE_COLA):
        with planted(fault):
            changed = check(p, "recompute", tmp_path)
        assert label(changed) == ("open", None)
        assert changed["ours"]["recomputed"] != due
        assert (changed["annual_ours"] == row["annual_ours"]) == (fault == LATE_COLA)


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
    # Change both copies, so that the amount itself has to give it away.
    copies = [a["amounts"] for a in row["annual_ssa"] if a["date"] == str(p.benefit)]
    for amounts in (row["ssa"], *copies):
        amounts[key] = wage.money(Fraction(amounts[key]) + step)
    opens(p, row, "SSA award at")


def guaranteed(claim):
    # Eligible in 1983 with average monthly wages of $54. The December 1978 table
    # gives $86.60, more than the wage-indexed formula.
    wages = [4000, 4000, 4000, 1000, 1040, 1160, 1240, 1360, 370]
    return Person(
        date(1922, 1, 1), "female", dict(enumerate(wages, 1975)), claim, date(1999, 12, 1)
    )


def restate(person, row, day, method, pia, maximum):
    """Change SSA's award on one date, and every amount that follows from it."""
    at = replace(person, benefit=day)
    amounts = wage.family(at, Fraction(pia), Fraction(maximum), down=wage.ssa_dime)
    worker = amounts.pop("exact")["worker"]
    awards = [a for a in row["annual_ssa"] if a["date"] == str(day)]
    if day == person.benefit:
        awards.append({"amounts": row["ssa"], **row})
    assert awards
    for award in awards:
        award["amounts"].update(amounts, pia=pia)
        award["methods"][:] = [method]
        award["detail"].update(method=method, worker_exact=worker)


@pytest.mark.parametrize(
    ("award", "expected"),
    [
        (("N", "144.90", "218.00"), ("disagreed", "transitional")),
        # The wage-indexed amount, although the guarantee is higher.
        (("L", "114.00", "171.90"), ("open", None)),
        # The guarantee with 2.5 percent for 1999, which starts in July 2001.
        (("N", "145.10", "218.20"), ("open", None)),
        (("N", "144.90", "218.10"), ("open", None)),
    ],
)
def test_guarantee_amount_and_method(tmp_path, award, expected):
    p = guaranteed(date(1999, 12, 1))
    row = evidence.run(p, "retired", tmp_path, "guarantee")
    healthy = deepcopy(row)
    restate(p, row, p.benefit, *award)
    assert (row == healthy) == (expected[0] == "disagreed")
    assert row["detail"]["pias"]["Transitional Guarantee (1977 Act)"] == "144.90"
    row = explain(p, row)
    assert label(row) == expected
    if expected[0] == "open":
        reason = "SSA method at" if award[0] == "L" else "SSA award at"
        assert reason in row["checks"]["mismatches"]["proof"]


@pytest.mark.parametrize("method", ["L", "N"])
@pytest.mark.parametrize("day", [(1997, 12), (1998, 1), (1999, 1), (1999, 12)])
def test_guarantee_on_every_date(tmp_path, day, method):
    p = guaranteed(date(1997, 12, 1))
    row = evidence.run(p, "retired", tmp_path, "guarantee")
    assert label(explain(p, deepcopy(row))) == ("disagreed", "transitional")
    day = date(*day, 1)
    at = replace(p, benefit=day)
    # The wage-indexed award, or a guarantee that starts from $86.70.
    award = wage.ordinary(at, 1983, 76)
    if method == "N":
        award = wage.increase(at, 1983, Fraction("86.70"))
    restate(p, row, day, method, *map(wage.money, award))
    opens(p, row, "SSA method at" if method == "L" else "SSA award at")


def test_guarantee_conditions():
    p = guaranteed(date(1999, 12, 1))
    assert wage.guarantee(p, False)[1] == (Fraction("144.90"), 218)
    assert wage.award(p, 76)[0] == "N"
    late = {y: a for y, a in p.earnings.items() if y > 1978}
    for facts in ({"birth": date(1922, 1, 2)}, {"onset": date(1983, 6, 1)}, {"earnings": late}):
        assert wage.guarantee(replace(p, **facts), False) is None
    assert wage.guarantee(p, True) is None
    # The special minimum has to beat the guarantee as well as the wage-indexed $114.
    for least, method in ((120, "N"), (150, "C")):
        amounts = Fraction(least), Fraction(least * 3, 2)
        with patch.object(wage, "minimum", return_value=amounts):
            assert wage.award(p, 76)[0] == method
    # On a tie the earlier method wins.
    equal = (Fraction("144.90"), Fraction(218))
    assert wage.winner(p, *equal, equal)[0] == "L"
    # The program asks when the record starts, and the law asks for wages before 1979.
    empty = replace(p, earnings={1978: 0, **late})
    method, codes, award = wage.award(empty, wage.indexed(empty)[2])
    assert method == "N"
    with pytest.raises(ValueError, match="positive pre-1979 wages"):
        causes.lawful(empty, codes, award, {"method": method})


def test_law_holds_with_rules_switched_off():
    # The special minimum hides a guarantee that the law doesn't allow. Switched off,
    # it brings that guarantee to light.
    p = guaranteed(date(1999, 12, 1))
    p = replace(p, earnings={1978: 0, **{y: a for y, a in p.earnings.items() if y > 1978}})
    average = wage.indexed(p)[2]
    audit = {"observed_or_inferred": {"aime": average}}
    row = {"family": "retired", "annual_aimes": [[1999, average]], "checks": audit}
    with patch.object(wage, "minimum", return_value=(Fraction(150), Fraction(225))):
        assert wage.award(p, average)[0] == "C"
        assert wage.award(p, average, {"C"})[0] == "N"
        with pytest.raises(ValueError, match="positive pre-1979 wages"):
            causes.involved(p, row, {"C"})
        # A high wage after the claim puts the ordinary amount ahead of the guarantee from the
        # next January. The first award still breaks the law.
        p = replace(p, earnings={**p.earnings, 1999: 30000}, benefit=date(2000, 12, 1))
        latest = wage.indexed(p)[2]
        assert wage.award(p, latest, {"C"})[0] == "L"
        row["annual_aimes"].append([2000, latest])
        row["checks"] = {"observed_or_inferred": {"aime": latest}}
        with pytest.raises(ValueError, match="positive pre-1979 wages"):
            causes.involved(p, row, {"C"})


def credited(wages, claim):
    # Born on 2 January 1925, so that a month's credit is worth 7/2400 of the PIA.
    return Person(date(1925, 1, 2), "male", wages, claim, date(1996, 1, 1))


@pytest.mark.parametrize(
    ("wage_level", "claim", "exact", "paid"),
    [
        # 445.70 x (1 + 7/2400) = 446.99996, which SSA pays as $447.
        (13940, date(1990, 2, 1), ("447.00", "446.90"), ("447.00", "446.00")),
        # 440.30 x (1 + 133/2400) = 464.69996. The payments are the same whole dollars.
        (13580, date(1991, 8, 1), ("464.70", "464.60"), ("464.00", "464.00")),
    ],
)
def test_sides_round_differently(tmp_path, wage_level, claim, exact, paid):
    row = check(credited(dict.fromkeys(range(1978, 1988), wage_level), claim), "retired", tmp_path)
    assert row["methods"] == ["L"]
    assert (row["detail"]["worker_exact"], row["exact"]["worker"]) == exact
    assert (row["ssa"]["worker"], row["ours"]["worker"]) == paid
    assert label(row) == ("open", None)
    assert "Unreconciled ordinary award" in row["checks"]["mismatches"]["proof"]
    assert row["ssa_verified"]


def test_trial_rounds_as_ssa_does(tmp_path):
    # A quarter of the old wage base earns 30 years of coverage. Without the special minimum
    # SSA would pay the $447 above, and our engine pays $446.
    wages = {y: int(wage.OLD_BASE[y] / 4) for y in range(1951, 1981)}
    row = check(credited({**wages, 1985: 168}, date(1990, 2, 1)), "retired", tmp_path)
    assert row["methods"] == ["C"]
    assert label(row) == ("open", None)
    assert "No rule set" in row["checks"]["mismatches"]["proof"]
    trial = row["trials"]["special_minimum"]
    assert (trial["ssa"]["pia"], trial["ssa"]["worker"]) == ("445.70", "447.00")
    assert (trial["ours"]["pia"], trial["ours"]["worker"]) == ("445.70", "446.00")


def test_rounding_of_a_hair_under_a_dime():
    # BenefitAmount.cpp:38–39 adds 0.0005 to ten times the amount.
    for value in ("0.09996", "445.09996"):
        assert wage.ssa_dime(Fraction(value)) - wage.dime(Fraction(value)) == Fraction(1, 10)
    assert wage.ssa_dime(Fraction("0.09994")) == wage.dime(Fraction("0.09994")) == 0


def test_wage_on_a_half_cent(tmp_path):
    # $8,736 in 1973 is $23,164.375 at 1989 wages. SSA's doubles come out just under it.
    p = list(generate("retired_family", 842, 3))[-1]
    assert (p.earnings[1973], wage.eligibility(p)) == (8736, 1991)
    assert wage.indexed(p)[0][1973] == Fraction("23164.37")
    assert label(check(p, "retired_family", tmp_path)) == ("agreed", None)


def test_reindexed_wage_on_a_half_cent(tmp_path):
    # The widow turns 60 in 2003, so $2,961 in 1973 is $12,860.125 at 2001 wages. SSA's doubles
    # come out just under it. Another cent would raise the average by $1 and pay $766.80.
    day = date(2003, 1, 1)
    widow = Claim("widow", date(1943, 1, 2), day)
    wages = {1973: 2961, 1974: 4462}
    p = Person(date(1955, 1, 2), "male", wages, day, day, (widow,), date(1984, 1, 1))
    row = check(p, "survivor", tmp_path)
    assert (row["methods"], row["ssa"]["0.full"]) == (["W"], "766.50")
    assert label(row) == ("disagreed", "reindexed")


@pytest.mark.parametrize(
    ("amount", "exact", "cents"), [(2016, "5345.625", 534563), (8736, "23164.375", 2316437)]
)
def test_half_cent_with_and_without_a_fused_step(amount, exact, cents):
    # A compiler may join the multiplication by 100 and the addition of 0.5 in
    # WageIndGeneral.cpp:126, and round once instead of twice.
    assert amount * wage.NAWI[1989] / wage.NAWI[1973] == Fraction(exact)
    value = float(wage.NAWI[1989]) * amount / float(wage.NAWI[1973])
    fused = floor(float(Fraction(value) * 100 + Fraction(1, 2)))
    assert wage.ssa_indexed(amount, 1973, 1989) * 100 == fused == cents


def test_every_amount_rounds_on_its_own_side():
    """Round SSA's side down to the dollar. Its amounts lose their cents, and ours keep them."""

    def whole(value):
        return Fraction(int(value))

    people = [
        guaranteed(date(1984, 1, 1)),
        HIDDEN_WORKER,
        *(next(generate(f, 1, s)) for f in ("retired_family", "disabled") for s in range(6)),
        *(list(generate("survivor", i + 1, 520317407))[-1] for i in (217, 407)),
    ]
    methods = set()
    # A payment before the first cost-of-living increase shows how the first amount rounds.
    # The guarantee starts in 1983 from a table that rounds up, so begin with its increase.
    # A disabled worker can't have it, and shows the first maximum in 1983 too.
    dated = [replace(p, benefit=day) for p in people for day in (p.claim, p.benefit)]
    for p in [p for p in dated if p.onset or p.benefit >= date(1983, 12, 1)]:
        aime = wage.indexed(p)[2]
        ours = wage.alternative(p, aime)
        with patch.object(wage, "ssa_dime", whole):
            for without in ((), ("C",), ("C", "N"), ("C", "N", "W")):
                _, codes, award = wage.award(p, aime, without)
                methods |= set(codes)
                rounded = [v for k, v in award.items() if k.split(".")[-1] in KEYS]
                rounded += award["pias"].values()
                assert {a[-3:] for a in rounded} == {".00"}, (p, without)
            assert wage.alternative(p, aime) == ours
        exact = wage.family(p, Fraction(999), Fraction(1500), down=whole)["exact"]
        assert all(exact[k][-3:] == ".00" for k in exact if k.split(".")[-1] in KEYS)
    assert methods == {"L", "N", "C", "W"}
    # 150 percent of $661 is $991.50. The first increase would hide the 50 cents.
    p = next(generate("disabled", 1, 4))
    p = replace(p, benefit=p.claim)
    with patch.object(wage, "ssa_dime", whole):
        first = wage.award(p, wage.indexed(p)[2])[2]
        assert (first["pia"], first["maximum"]) == ("661.00", "991.00")
        start = replace(guaranteed(date(1983, 6, 1)), benefit=date(1983, 6, 1))
        assert wage.guarantee(start, False)[1] == (Fraction("86.60"), 129)


KEYS = {"pia", "maximum", "worker_exact", "worker", "full", "paid", "rate"}


def test_ties_between_methods():
    # PiaCal::setHighPia replaces the winner only with a higher PIA, and the winner
    # brings its own maximum. The order is wage-indexed, guarantee, special minimum.
    p = guaranteed(date(1999, 12, 1))
    low, high = Fraction(100), Fraction(120)

    def win(wage_indexed, transitional, least, **more):
        with patch.object(wage, "minimum", return_value=(least, Fraction(303))):
            return wage.winner(p, wage_indexed, Fraction(301), (transitional, 302), **more)[:3]

    assert win(high, low, high) == ("L", high, 301)
    assert win(low, high, high) == ("N", high, 302)
    assert win(high, high, high) == ("L", high, 301)
    assert win(low, low, high) == ("C", high, 303)
    # With the winner switched off, the next method brings its own maximum.
    assert win(low, high, high, without={"N"}) == ("C", high, 303)
    assert win(high, high, high, without={"C", "N"}) == ("L", high, 301)
    # Nothing beats a high PIA that starts at zero.
    assert win(Fraction(0), Fraction(0), Fraction(0)) == (" ", 0, 301)
    assert win(Fraction(0), low, Fraction(0)) == ("N", low, 302)


@pytest.mark.parametrize("relatives", [0, 1])
def test_no_amount_above_zero(tmp_path, relatives):
    day = date(1983, 10, 1)
    spouse = Claim("divorced", date(1918, 1, 2), day)
    p = Person(date(1921, 1, 2), "male", {1978: 200}, day, day, (spouse,) * relatives)
    row = check(p, "retired_family", tmp_path)
    blanks = [" "] * (1 + relatives)
    assert (row["methods"], row["detail"]["method"]) == (blanks, " ")
    assert row["ssa"]["pia"] == row["ssa"]["maximum"] == "0.00"
    assert label(row) == ("not_insured", None)
    # A method that SSA didn't print, or no method where it did, opens the family.
    changed = dict(deepcopy(row), bucket="open", methods=["L", *blanks[1:]])
    assert label(explain(p, changed)) == ("open", None)


def test_relative_with_and_without_a_method(tmp_path):
    # OnePage.cpp:217–229 leaves a gap where a relative has no method.
    day = date(1983, 10, 1)
    spouse = Claim("divorced", date(1918, 1, 2), day)
    for wages, letter, other in (({1978: 200}, " ", "L"), (HIDDEN, "C", " ")):
        p = Person(date(1921, 1, 2), "male", wages, day, day, (spouse,))
        result, _ = evidence.observe(p, tmp_path, "gap")
        text = evidence.artifact(tmp_path / "details.out", "gap")
        assert result["benefits"][1]["method"] == letter
        assert checks.award_detail(p, result, text)["method"] == letter
        for key, wrong in (("method", other), ("bic", "C1")):
            changed = deepcopy(result)
            changed["benefits"][1][key] = wrong
            with pytest.raises(ValueError, match="SSA family detail"):
                checks.award_detail(p, changed, text)


def test_reindexed_benefit_without_a_winner(tmp_path):
    # $119 in a year gives a death PIA of zero. The reindexed amount is above zero, and
    # piacal.cpp:205–215 pays it. RS 00615.302 B.1 asks for a death PIA by one of three methods.
    day = date(2013, 1, 1)
    widow = Claim("divorced_widow", date(1953, 1, 2), day)
    p = Person(date(1951, 1, 2), "male", {1986: 119}, day, day, (widow,), date(1988, 1, 1))
    row = evidence.run(p, "survivor", tmp_path, "zero")
    assert (row["methods"], row["detail"]["method"], row["ssa"]["pia"]) == (["W"], " ", "0.00")
    assert (row["ssa"]["0.full"], row["ssa"]["0.paid"]) == ("1.80", "1.00")
    healthy = explain(p, deepcopy(row))
    assert label(healthy) == ("open", None)
    assert "RS 00615.302 B.1" in healthy["checks"]["mismatches"]["proof"]
    # Saved evidence that leaves the benefit out opens too.
    for amounts in (row["ssa"], row["annual_ssa"][0]["amounts"]):
        amounts.update({"0.full": "0.00", "0.paid": "0.00"})
    for award in (row, row["annual_ssa"][0]):
        award["methods"][:] = [" "]
    row = explain(p, row)
    assert label(row) == ("open", None)
    assert "SSA method" in row["checks"]["mismatches"]["proof"]


# Born on 2 January 1921, with a quarter of the old wage base in each year from 1953
# through 1979. That gives 30 years of coverage. The guarantee beats the wage-indexed
# formula, and the special minimum beats both.
HIDDEN = {
    **{y: int(wage.OLD_BASE[y] / 4) for y in range(1953, 1980)},
    1980: 21000,
    1981: 29700,
    1982: 32400,
}


HIDDEN_WORKER = Person(date(1921, 1, 2), "male", HIDDEN, date(1983, 2, 1), date(1990, 1, 1))


@pytest.mark.parametrize(
    ("claim", "alone"),
    [
        # Under the special minimum, delayed credits apply to the guarantee.
        (
            date(1990, 1, 1),
            {
                "special_minimum": ("435.80", "683.90", "488.00"),
                "transitional": ("437.60", "656.80", "484.00"),
                "special_minimum+transitional": ("432.40", "674.70", "484.00"),
            },
        ),
        # Without credits the guarantee changes nothing that SSA paid. It still takes
        # over once the special minimum is switched off.
        (
            date(1986, 1, 1),
            {
                "special_minimum": ("379.30", "595.10", "379.00"),
                "transitional": ("380.90", "571.60", "380.00"),
                "special_minimum+transitional": ("376.40", "587.30", "376.00"),
            },
        ),
    ],
)
def test_guarantee_behind_the_special_minimum(tmp_path, claim, alone):
    p = Person(date(1921, 1, 2), "male", HIDDEN, claim, claim)
    row = check(p, "retired", tmp_path)
    assert row["methods"] == ["C"]
    assert label(row) == ("disagreed", "special_minimum+transitional")
    keys = ("pia", "maximum", "worker")
    assert {k: tuple(map(t["ssa"].get, keys)) for k, t in row["trials"].items()} == alone
    assert row["why_pair"].endswith(
        "Without that, SSA would have selected the transitional guarantee."
    )
    assert row["why_pair"].count("SSA selected") == 1


@pytest.mark.parametrize(
    ("index", "all_rules", "alone", "ordinary"),
    [
        (
            217,
            [("369.50", "158.00"), *2 * [("277.10", "166.00")]],
            [("319.20", "136.00"), *2 * [("236.40", "141.00")]],
            [("315.20", "135.00"), *2 * [("236.40", "141.00")]],
        ),
        (407, [("437.60", "312.00")], [("437.30", "312.00")], [("428.50", "306.00")]),
    ],
)
def test_reindexing_behind_the_special_minimum(tmp_path, index, all_rules, alone, ordinary):
    # Two families of the 9,000 run. piacal.cpp:205-215 gives the widow the reindexed
    # amount whenever it beats the winning PIA.
    p = list(generate("survivor", index + 1, 520317407))[-1]
    row = check(p, "survivor", tmp_path)
    assert set(row["methods"]) == {"C"}
    assert label(row) == ("disagreed", "special_minimum+reindexed")
    # The full and the paid amount of every relative, with each set of rules switched off.
    due = {
        "special_minimum": alone,
        "reindexed": all_rules,
        "special_minimum+reindexed": ordinary,
    }

    def relatives(amounts):
        count = range(len(p.relatives))
        return [(amounts[f"{i}.full"], amounts[f"{i}.paid"]) for i in count]

    assert relatives(row["ssa"]) == all_rules
    assert {name: relatives(t["ssa"]) for name, t in row["trials"].items()} == due
    assert all(relatives(t["ours"]) == ordinary for t in row["trials"].values())
    assert row["why_pair"].endswith("a higher reindexed widow(er) benefit.")


def test_every_smaller_set_leaves_a_difference(tmp_path):
    row = check(HIDDEN_WORKER, "retired", tmp_path)
    assert label(row) == ("disagreed", "special_minimum+transitional")
    for name, pair in row["trials"].items():
        assert (pair["ssa"] == pair["ours"]) == (name == row["cause"]), name


@pytest.mark.parametrize("name", ["special_minimum", "transitional", "reindexed"])
def test_conflicting_copies_of_an_amount(tmp_path, name):
    if name == "transitional":
        p = list(generate("retired", 2, 7))[-1]
    else:
        p = from_dict(json.loads((HERE / f"smallest/{name}.json").read_text())["person"])
    row = evidence.run(p, "survivor" if p.death else "retired", tmp_path, "copies")
    assert label(explain(p, deepcopy(row))) == ("disagreed", name)
    for item in (row, row["annual_ssa"][0]):
        side = "ssa" if item is row else "amounts"
        for key in ("insured", "pia", "maximum"):
            changed = deepcopy(row)
            target = changed if item is row else changed["annual_ssa"][0]
            amounts = target[side]
            # The detail holds the right amount. The award and SSA's own lines hold a wrong one.
            target["detail"][key] = amounts[key]
            amounts[key] = False if key == "insured" else "1.00"
            target["raw_output"] = printed(p, target, amounts)
            opens(p, changed, at=key)


def opens(p, row, reason="Two saved copies", *, at=None):
    """Judge the row, and hold the verdict and its reason to what they have to be."""
    row = explain(p, row)
    assert label(row) == ("open", None), at
    assert reason in row["checks"]["mismatches"]["proof"], at


def test_two_copies_that_agree(tmp_path):
    p = next(generate("retired", 1, 0))
    row = evidence.run(p, "retired", tmp_path, "copies")
    row["detail"]["pia"] = row["ssa"]["pia"]
    assert label(explain(p, row)) == ("agreed", None)


def test_conflicting_copies_of_a_recomputation(tmp_path):
    p = next(generate("recompute", 1, 81))
    row = evidence.run(p, "recompute", tmp_path, "copies")
    assert label(explain(p, deepcopy(row))) == ("agreed", None)
    changed = deepcopy(row)
    changed["ssa"]["insured"], changed["retirement"]["insured"] = False, True
    opens(p, changed)
    changed = deepcopy(row)
    changed["retirement"]["pia"] = "1.00"
    opens(p, changed)
    # The last January award is the final award. No rebuild checks how many years it lists.
    changed = deepcopy(row)
    last = changed["annual_ssa"][-1]
    assert last["date"] == str(p.benefit)
    last["checks"] = dict(last["checks"], indexed_years=1)
    opens(p, changed)
    # A rule explains this family from the rebuilt amounts, whatever the saved one says.
    p = crossover(7780)
    row = evidence.run(p, "recompute", tmp_path, "copies")
    assert label(explain(p, deepcopy(row))) == ("disagreed", "small_increase")
    row["ssa"]["recomputed"] = "1.00"
    opens(p, row, "Inconsistent final PIA")


def test_conflicting_copies_of_ssas_own_lines(tmp_path):
    p = next(q for q in generate("retired_family", 9, 0) if q.claim < q.benefit)
    row = evidence.run(p, "retired_family", tmp_path, "copies")
    assert label(explain(p, deepcopy(row))) == ("disagreed", "special_minimum")
    for index in (None, 0):
        changed = deepcopy(row)
        item = changed if index is None else changed["annual_ssa"][index]
        amounts = item["ssa"] if index is None else item["amounts"]
        pia = amounts["pia"].rjust(8)
        text = item["raw_output"]
        for old, new in ((pia, "1.00".rjust(8)), (" C ", " L ")):
            assert old in text
            item["raw_output"] = text.replace(old, new)
            opens(p, deepcopy(changed), at=(index, new))


def copies(p, row):
    """SSA's final award, and the yearly award of the same date. Each with its amounts."""
    same = [award for award in row["annual_ssa"] if award["date"] == str(p.benefit)]
    return [(row, row["ssa"]), *((award, award["amounts"]) for award in same)]


@pytest.mark.parametrize(("family", "index"), [("retired_family", 1), ("retired_family", 3)])
def test_amount_away_from_its_name(tmp_path, family, index):
    # SSA's lines state every amount. The award has to state it too, under the same name.
    p = list(generate(family, index + 1, 0))[-1]
    row = evidence.run(p, family, tmp_path, "names")
    assert label(explain(p, deepcopy(row))) == ("agreed", None)
    assert len(copies(p, row)) == 1 + (p.claim == p.benefit)
    for key in row["ssa"].keys() - {"insured"}:
        for amount in ("9999.00", row["ssa"][key]):
            changed = deepcopy(row)
            for item, amounts in copies(p, changed):
                item["raw_output"] = printed(p, item, {**amounts, key: amount})
                item["detail"][key] = amounts.pop(key)
            opens(p, changed, "SSA's lines at", at=(key, amount))
        # The final award keeps its amounts together, and only a recomputation has two places.
        changed = deepcopy(row)
        changed["retirement"] = {key: changed["ssa"].pop(key)}
        opens(p, changed, "under its own name", at=key)
        # The first yearly award alone.
        changed = deepcopy(row)
        award = changed["annual_ssa"][0]
        award["detail"][key] = award["amounts"].pop(key)
        opens(p, changed, "SSA's lines at", at=key)


def test_recomputation_away_from_its_name(tmp_path):
    p = next(generate("recompute", 1, 81))
    row = evidence.run(p, "recompute", tmp_path, "names")
    del row["ssa"]["pia"]
    opens(p, row, "under its own name")


def test_lines_belong_to_the_family(tmp_path):
    p = list(generate("retired_family", 4, 0))[-1]
    row = evidence.run(p, "retired_family", tmp_path, "lines")
    worker, divorced, child = row["raw_output"].splitlines()
    wrong = printed(p, row, {**row["ssa"], "worker": "9999.00"}).splitlines()[0]
    stranger = child.replace("05/01/1986", "05/01/1985")
    assert stranger != child
    # Each of these states three methods, and no amount that contradicts the award. The two
    # relatives have the same amounts.
    for lines in (
        [wrong, worker, divorced],
        [worker, divorced, stranger],
        [worker, divorced, child.replace(" C1 ", " C2 ")],
        [worker, child, divorced],
    ):
        changed = deepcopy(row)
        changed["raw_output"] = "\n".join(lines) + "\n"
        opens(p, changed, "SSA's lines at", at=lines)


def test_amount_that_one_nested_copy_holds(tmp_path):
    first, second = {"pias": {"a": "1.00", "b": "2.00"}}, {"pias": {"b": "2.00", "c": "3.00"}}
    assert causes.join(first, second) == {"pias": {"a": "1.00", "b": "2.00", "c": "3.00"}}
    assert first == {"pias": {"a": "1.00", "b": "2.00"}}
    p = next(generate("recompute", 1, 81))
    row = evidence.run(p, "recompute", tmp_path, "nested")
    # A disability method, for a worker who isn't disabled.
    extra = {"Wage-Indexed Formula Non-Freeze (1977 Act)": "99999.00"}
    row["retirement"]["pias"] = row["detail"]["pias"] | extra
    opens(p, row, f"SSA award at {p.benefit} differs in ['pias']")


def test_saved_wage_control(tmp_path):
    for family, seed, index in (("retired", 0, 1), ("survivor", 0, 98), ("recompute", 81, 0)):
        p = list(generate(family, index + 1, seed))[-1]
        row = evidence.run(p, family, tmp_path, "control")
        assert label(explain(p, deepcopy(row)))[0] in ("agreed", "disagreed")
        for key in row["wage_only"]:
            changed = deepcopy(row)
            changed["wage_only"][key] = "99999.00"
            opens(p, changed, "wage-only control", at=(family, key))
        opens(p, dict(deepcopy(row), wage_only=None), "wage-only control", at=family)


def test_saved_penny_differences(tmp_path):
    # $2,016 in 1973 is $5,345.625 at 1989 wages. SSA rounds it up, and our code keeps it.
    p = list(generate("retired_family", 196, 520317407))[-1]
    row = evidence.run(p, "retired_family", tmp_path, "pennies")
    assert label(explain(p, deepcopy(row))) == ("agreed", None)
    audits = [row["checks"], *(award["checks"] for award in row["annual_ssa"])]
    assert all(a["indexed_penny"] == {"1973": ["5345.62", "5345.63"]} for a in audits)
    for i in range(len(audits)):
        for edit in (
            {"1973": ["5345.62", "99999.00"]},
            {"1973": ["99999.00", "5345.63"]},
            {"1973": ["99999.00", "99999.01"]},
            {"1973": ["5345.62", "5345.63"], "1974": ["1.00", "1.01"]},
            {},
        ):
            changed = deepcopy(row)
            award = changed["annual_ssa"][i - 1] if i else changed
            award["checks"]["indexed_penny"] = edit
            opens(p, changed, "The saved audit", at=(i, edit))


def late_widow(birth, onset, claim):
    widow = Claim("disabled_widow", birth, claim, onset)
    wages = dict.fromkeys(range(1975, 1983), 4000)
    return Person(date(1950, 1, 2), "male", wages, claim, claim, (widow,), date(1983, 1, 1))


@pytest.mark.parametrize(
    ("onset", "claim", "amounts", "expected"),
    [
        # She was 53 and disabled in 1984, so RS 00615.302 B.1 rules out reindexing.
        (date(1984, 1, 1), date(1985, 1, 1), ("317.20", "226.00"), ("open", None)),
        (date(1985, 1, 1), date(1985, 7, 1), ("321.70", "230.00"), ("disagreed", "reindexed")),
    ],
)
def test_disabled_widow_eligible_before_her_claim(tmp_path, onset, claim, amounts, expected):
    # The program goes by the year of the claim, which is 1985 both times.
    p = late_widow(date(1931, 1, 2), onset, claim)
    row = check(p, "survivor", tmp_path)
    assert (row["methods"], row["ssa"]["0.full"], row["ssa"]["0.paid"]) == (["W"], *amounts)
    assert label(row) == expected
    if expected[0] == "open":
        assert "RS 00615.302 reindexed widow" in row["checks"]["mismatches"]["proof"]


@pytest.mark.parametrize(
    ("birth", "onset", "allowed"),
    [
        # Disabled long before she turns 50, on the day before her birthday.
        (date(1935, 1, 1), date(1980, 1, 1), False),
        (date(1935, 1, 2), date(1980, 1, 1), True),
        # Disabled after 50.
        (date(1931, 1, 2), date(1984, 12, 31), False),
        (date(1931, 1, 2), date(1985, 1, 1), True),
        # Disabled after 60, when she was eligible already.
        (date(1925, 1, 1), date(1986, 1, 1), False),
        (date(1925, 1, 2), date(1986, 1, 1), True),
    ],
)
def test_first_year_of_a_disabled_widow(birth, onset, allowed):
    p = late_widow(birth, onset, date(1987, 1, 1))
    award = ["W"], {"pia": "1.00", "0.full": "2.00"}, {"method": "L"}
    if allowed:
        causes.lawful(p, *award)
    else:
        with pytest.raises(ValueError, match="RS 00615.302 reindexed widow"):
            causes.lawful(p, *award)
        # A worker who dies in 1985 can't leave a widow who was eligible before.
        causes.lawful(replace(p, death=date(1985, 1, 1)), *award)


def test_annual_award_belongs_to_its_date_and_average(tmp_path):
    p = next(q for q in generate("retired_family", 9, 0) if q.claim < q.benefit)
    row = evidence.run(p, "retired_family", tmp_path, "annual")
    # Our side of a refused family isn't rebuilt, and no average changes a special minimum.
    assert row["annual_ssa"][0]["detail"]["method"] == "C"
    row.update(bucket="refused_ours", refusal="unsupported")
    assert label(explain(p, deepcopy(row))) == ("refused_ours", None)
    for name in ("year", "average", "date", "mismatches"):
        changed = deepcopy(row)
        pair, award = changed["annual_aimes"][0], changed["annual_ssa"][0]
        if name in ("year", "average"):
            pair[name == "average"] += 1
        elif name == "date":
            award["date"] = "1990-02-01"
        else:
            award["checks"]["mismatches"] = {"aime": [1, 2]}
        opens(p, changed, "inconsistent annual award", at=name)


@pytest.mark.parametrize("index", [1966, 0])
def test_conflicting_copies_of_nonpayable_amounts(tmp_path, index):
    if index:
        # Two payable children, a widow and a divorced widow who aren't payable.
        p = list(generate("survivor", index + 1, 20261216))[-1]
    else:
        day = date(2000, 2, 1)
        wages, widow = {1989: 50000, 1990: 60000}, Claim("widow", date(1940, 2, 2), day)
        p = Person(date(1931, 1, 2), "female", wages, day, day, (widow,), date(1992, 2, 1))
    row = evidence.run(p, "survivor", tmp_path, "copies")
    healthy = explain(p, deepcopy(row))
    assert label(healthy) == (("agreed" if index else "currently_only_widow"), None)
    for side in ("ours", "ssa"):
        for key in row["nonpayable"][side]:
            changed = deepcopy(row)
            changed["nonpayable"][side][key] = "99999.00"
            opens(p, changed, at=(side, key))
        # An amount that the whole household's award doesn't state.
        changed = deepcopy(row)
        changed["nonpayable"][side]["9.paid"] = "99999.00"
        opens(p, changed, "nonpayable amounts", at=side)
    if index:
        changed = deepcopy(row)
        changed["full_family"]["insurance"]["fully"] = True
        opens(p, changed)
        changed = deepcopy(row)
        changed["full_family"]["quarters"][min(row["quarters"])] += 1
        opens(p, changed)


@pytest.mark.parametrize("family", ["retired", "disabled", "survivor", "recompute"])
def test_saved_audit_follows_from_the_record(tmp_path, family):
    for p in generate(family, 40, 7):
        row = evidence.run(p, family, tmp_path, "audit")
        if label(explain(p, deepcopy(row))) == ("agreed", None):
            break
    else:
        pytest.fail("No agreed family")
    for index in [None, *range(len(row["annual_ssa"]))]:
        for name, edit in {
            "eligibility": lambda audit: audit.update(eligibility=audit["eligibility"] + 1),
            "index_witness": lambda audit: audit.update(index_witness=False),
            "benchmark": lambda audit: [
                audit[side].pop("benchmark") for side in ("expected", "observed_or_inferred")
            ],
            "penny": lambda audit: audit.update(indexed_penny={"aime": [1, 2]}),
        }.items():
            changed = deepcopy(row)
            edit((changed if index is None else changed["annual_ssa"][index])["checks"])
            assert label(explain(p, changed)) == ("open", None), (index, name)
        for side in ("expected", "observed_or_inferred"):
            assert "benchmark" in row["checks"]["expected"]
            for key, value in row["checks"]["expected"].items():
                changed = deepcopy(row)
                item = changed if index is None else changed["annual_ssa"][index]
                if key == "factor":
                    wrong = "0"
                elif key == "early_and_delayed":
                    wrong = [value[0] + 1, value[1]]
                else:
                    wrong = value + 1
                # Change the saved value on one side, and then on both.
                item["checks"][side][key] = wrong
                assert label(explain(p, deepcopy(changed))) == ("open", None), (index, side, key)
                other = "observed_or_inferred" if side == "expected" else "expected"
                item["checks"][other][key] = wrong
                assert label(explain(p, changed)) == ("open", None), (index, "both", key)


def test_invented_indexing_year(tmp_path):
    # Nothing indexes the wages of the last two years before an early death.
    day = date(2005, 1, 1)
    child = Claim("child", date(2000, 1, 2), day)
    p = Person(date(1940, 1, 2), "male", {2003: 4000, 2004: 4000}, day, day, (child,), day)
    row = evidence.run(p, "survivor", tmp_path, "witness")
    assert label(explain(p, deepcopy(row))) == ("agreed", None)
    assert not row["checks"]["index_witness"]
    row["checks"]["observed_or_inferred"]["benchmark"] = 1990
    opens(p, row, "The saved audit")


def printed(p, row, award):
    """SSA's main output for a family, with the amounts of another award."""
    lines = row["raw_output"].splitlines()
    for i, line in enumerate(lines):
        # A living worker has the first line.
        member = i - ("worker" in award)
        keys = (f"{member}.full", f"{member}.paid") if member >= 0 else ("worker",)
        amounts = "".join(award[k].rjust(8) for k in ("pia", "maximum", *keys))
        lines[i] = line[:22] + amounts + line[22 + len(amounts) :]
    return "\n".join(lines) + "\n"


def test_restated_average(tmp_path):
    """Lower SSA's average by a dollar at every date, and restate every award that follows.

    Cents that our engine doesn't round put this family's averages at 1,651 on our side and
    1,652 on SSA's. A dollar less on SSA's side makes every amount agree. Only the audit,
    which works the average out from the record, can tell.
    """
    p = list(generate("retired_family", 479, 520317407))[-1]
    row = evidence.run(p, "retired_family", tmp_path, "average")
    healthy = explain(p, deepcopy(row))
    assert "Different wage-indexed AIMEs" in healthy["checks"]["mismatches"]["proof"]
    # Give each copy of a value its own place, as in a saved file.
    row = json.loads(json.dumps(row, default=str))
    for item in [*row["annual_ssa"], row]:
        day = item.get("date", str(p.benefit))
        observed = item["checks"]["observed_or_inferred"]
        observed["aime"] -= 1
        _, _, award = wage.award(replace(p, benefit=date.fromisoformat(day)), observed["aime"])
        item["raw_output"] = printed(p, item, award)
        amounts = item["ssa"] if item is row else item["amounts"]
        amounts.update({k: award[k] for k in amounts})
        item["detail"].update({k: award[k] for k in item["detail"] if k != "method"})
    for pair in row["annual_aimes"]:
        pair[1] -= 1
    row["wage_only"] = evidence.displayed(evidence.rebuild(p, row))
    changed = explain(p, deepcopy(row))
    assert label(changed) == ("open", None)
    assert "audit" in changed["checks"]["mismatches"]["proof"]
    with patch.object(checks, "verify_audit"):
        assert label(explain(p, row)) == ("not_insured", None)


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
