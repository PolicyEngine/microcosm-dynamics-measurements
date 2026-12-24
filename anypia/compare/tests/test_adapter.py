from collections import Counter
from dataclasses import replace
from datetime import date
from fractions import Fraction

import pytest

from adapter import (
    base_years,
    beneficiary,
    calculate,
    credit_months,
    eligibility,
    insurance,
    reduction,
    ssa_case,
)
from checks import check, detail_values, implicit_months
from people import (
    CHANGES,
    FAMILIES,
    LAST,
    Claim,
    Person,
    attained,
    boundaries,
    cohort,
    first_month,
    fra,
    generate,
    shift,
)
from pinned import COLAS, PARAMS, cases, gross
from wage import effective_rates


def retired(birth):
    first = first_month(birth)
    return Person(birth, "female", dict.fromkeys(range(1980, 2000), 20000), first, first)


@pytest.mark.parametrize("family", FAMILIES)
def test_generated(family):
    people = list(generate(family, 160, 137))
    assert people == list(generate(family, 160, 137))
    assert people != list(generate(family, 160, 138))
    hits = Counter()
    for person in people:
        hits.update(boundaries(person))
        assert min(person.earnings) >= 1951
        assert 1983 <= eligibility(person) <= person.benefit.year
        assert person.claim <= person.benefit <= LAST
        assert len([m for m in person.relatives if m.relationship == "child"]) <= 4
        if person.death:
            assert person.relatives and shift(person.death, 0) <= person.claim
        elif person.onset:
            assert person.benefit < fra(person.birth)
            assert person.claim == shift(person.onset, 5 + (person.onset.day > 1))
        else:
            assert person.claim >= first_month(person.birth)
        if family == "recompute":
            assert person.claim.year < max(person.earnings) + 1 <= person.benefit.year
    for year in range(1983 + (family == "recompute"), 2025):
        assert hits[f"year_{year}"]
    if family in ("retired", "retired_family", "recompute"):
        assert all(hits[f"cohort_{y}"] for y in CHANGES)
        assert all(hits[f"claim_age_{n}"] for n in range(62, 74))
    if family == "survivor":
        assert hits["death_after_fra"] and hits["death_before_62"] and hits["death_between"]
    if family == "insured":
        assert {p.kind for p in people} == {"retirement", "survivor", "disability"}


def test_january_attainment():
    births = [date(1943, 1, d) for d in (1, 2, 3)]
    one, two, three = map(retired, births)
    assert [eligibility(p) for p in (one, two, three)] == [2004, 2005, 2005]
    assert cohort(one.birth) == 1942
    assert attained(one.birth, 744) == date(2004, 12, 1)
    assert one.claim == two.claim == date(2005, 1, 1)
    assert three.claim == date(2005, 2, 1)
    assert reduction(one.birth, one.claim) == 45
    assert reduction(two.birth, two.claim) == 48
    assert reduction(three.birth, three.claim) == 47


def test_credits_year_end_and_cap():
    worker = retired(date(1943, 1, 2))
    claim = date(2011, 7, 1)
    late = replace(worker, claim=claim, benefit=claim)
    assert credit_months(late) == 24
    assert credit_months(replace(late, benefit=date(2012, 1, 1))) == 30
    assert credit_months(replace(late, claim=LAST, benefit=LAST)) == 48
    assert credit_months(replace(late, death=claim)) == 30
    # Forty credits, last four during 2010, earliest qualifying quarter Q4.
    wages = dict.fromkeys(range(2001, 2011), 20000)
    assert credit_months(replace(late, earnings=wages)) == 3


def test_quarters_and_mapping():
    worker = retired(date(1941, 12, 2))
    ten = replace(worker, earnings=dict.fromkeys(range(1968, 1978), 8000))
    assert insurance(ten)
    assert ssa_case(ten).extra_records == ("96" + "4" * 10,)
    assert not insurance(replace(ten, earnings={**ten.earnings, 1971: 0}))
    for family in FAMILIES:
        p = next(generate(family, 1, 3))
        case = ssa_case(p)
        assert cases.dumps(cases.loads(cases.dumps(case))) == cases.dumps(case)
        assert (case.entitlement is None) == bool(p.death)
        assert len(case.family) == len(p.relatives)


def test_widow_and_disabled():
    p = retired(date(1942, 1, 2))
    widow = Claim("widow", date(1942, 1, 2), date(2002, 1, 1))
    b = beneficiary(0, widow, None)
    assert b.reduction_period_months == b.reduction_months == 66
    assert beneficiary(1, replace(widow, relationship="disabled_widow"), None).reduction_months == 0
    assert eligibility(replace(p, death=date(1998, 12, 31))) == 1998
    assert eligibility(replace(p, onset=date(2005, 1, 1))) == 2004


def test_currently_only_rejects_widow():
    record = gross.WorkerRecord(
        gross.FamilyKind.SURVIVOR,
        2002,
        Fraction(500),
        insured_at_death=gross.InsuredAtDeath.CURRENTLY_ONLY,
    )
    widow = Claim("widow", date(1942, 1, 2), date(2002, 1, 1))
    with pytest.raises(gross.InvalidFamilyInput, match="requires a fully insured worker"):
        gross.family_benefits(
            gross.record_state(record, PARAMS),
            [beneficiary(0, widow, None)],
            payment_month=gross.YearMonth(2002, 1),
            params=PARAMS,
            standalone=True,
        )


def test_december_and_history_cutoff():
    p = retired(date(1943, 1, 2))
    nov = replace(p, benefit=date(2005, 11, 1))
    dec = replace(p, benefit=date(2005, 12, 1))
    current = calculate(nov, "retired")
    expected = gross.increase_by_colas(Fraction(current["pia"]), [COLAS[2005]])
    assert Fraction(calculate(dec, "retired")["pia"]) == expected
    assert base_years(replace(p, earnings={2004: 1, 2005: 2})) == {2004: 1}
    assert effective_rates(date(2001, 6, 1))[1999] == Fraction(24, 10)
    assert effective_rates(date(2001, 7, 1))[1999] == COLAS[1999] == Fraction(25, 10)


def test_independent_detail_check():
    p = replace(retired(date(1943, 1, 2)), earnings={1980: 1000})
    indexed = 1000 * PARAMS.nawi[2003] / PARAMS.nawi[1980]
    text = f"""I N D E X E D   E A R N I N G S
        80  {indexed:,.2f}  01  0.00
        Dividend:  100.00     Divisor months: 420
        01/2005  {int(indexed / 420)}  17.00*   0.75000"""
    result = {"benefits": [{"age_years": 62, "age_months": 0}]}
    values = check(p, result, text)
    assert not values["mismatches"]
    assert values["observed_or_inferred"]["benchmark"] == 2005
    result["benefits"][0]["age_months"] = 1
    broken = text.replace("0.75000", "0.80000").replace("420", "408")
    assert set(check(p, result, broken)["mismatches"]) >= {
        "age",
        "factor",
        "divisor",
        "early_and_delayed",
    }
    assert "indexed" in check(p, result, text.replace(f"{indexed:,.2f}", "100.00"))["mismatches"]
    assert detail_values("") == ({}, {})
    assert implicit_months("1.08000", Fraction("0.08")) == [0, 12]
