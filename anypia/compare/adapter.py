"""Translate the same facts independently to the two calculators.

Citations below use the unique file names under TOP/law. No SSA result is an
input here. Beneficiaries are identified by their position in the household.
"""

from dataclasses import replace
from datetime import date
from fractions import Fraction
from functools import lru_cache

import wage
from people import attained, cohort, computation_dates, distance, fra, shift
from pinned import COLAS, PARAMS, benefits, cases, coverage, gross, recompute, statutory_aime

BICS = {
    "spouse": "B",
    "divorced": "B6",
    "spouse_in_care": "B2",
    "widow": "D",
    "divorced_widow": "D6",
    "parent_in_care": "E",
    "disabled_widow": "W",
}
ROLES = dict(
    zip(
        BICS,
        (
            gross.Role.SPOUSE,
            gross.Role.DIVORCED_SPOUSE,
            gross.Role.SPOUSE_CHILD_IN_CARE,
            gross.Role.WIDOW,
            gross.Role.SURVIVING_DIVORCED_SPOUSE,
            gross.Role.MOTHER_FATHER,
            gross.Role.DISABLED_WIDOW,
        ),
    )
)
ROLES["child"] = gross.Role.CHILD


def ssa_month(day):
    return cases.Month(day.year, day.month)


def check_years(person):
    if min(person.earnings) < 1951:
        raise ValueError("The comparison covers earnings from 1951 on.")


def ssa_case(person):
    check_years(person)
    members = []
    children = 0
    for member in person.relatives:
        if member.relationship == "child":
            children += 1
            bic = f"C{children}"
        else:
            bic = BICS[member.relationship]
        members.append(cases.FamilyMember(bic, member.birth, ssa_month(member.start), member.onset))
    disability = ()
    claim = None if person.death else ssa_month(person.claim)
    if person.onset:
        waiting = shift(person.onset, int(person.onset.day != 1))
        disability = (cases.DisabilityPeriod(person.onset, claim, ssa_month(waiting)),)
    # FORMAT record 96, one digit per entered year through 1977.
    # ecfr_20cfr404_subpart_b.xml 404.140(b), "at least $50 in wages"
    # in a quarter. All four quarters have the same wages.
    early = range(min(person.earnings), min(1977, max(person.earnings)) + 1)
    digits = "".join("4" if person.earnings.get(y, 0) >= 200 else "0" for y in early)
    extra = ("96" + digits,) if digits else ()
    return cases.Case(
        "999999999",
        person.birth,
        person.sex,
        cases.BenefitType[person.kind.upper()],
        claim,
        person.earnings,
        ssa_month(person.benefit),
        person.death,
        disability,
        tuple(members),
        extra_records=extra,
    )


def month(day):
    return gross.YearMonth(day.year, day.month)


def eligibility(person):
    # poms_rs_00605_005.html A.2–4, "year of age 62 attainment", "year of
    # disability onset" (no earnings after onset), or earlier "year of death".
    year = attained(person.birth, 744).year
    event = person.death or person.onset
    return min(year, event.year) if event else year


def base_years(person):
    # ecfr_20cfr_404_282.xml, "January of the calendar year after" and
    # "earnings in the year of death ... effective for the month of death".
    end = person.death.year + 1 if person.death else person.benefit.year
    return {y: a for y, a in person.earnings.items() if y < end}


def reduction(birth, start):
    # ecfr_20cfr_404_410.xml, "months of entitlement prior to the month
    # you attain full retirement age". No withholding or breaks.
    return max(0, distance(start, fra(birth)))


def credit_months(person):
    # lii_usc_402_415_excerpts.txt 402(w)(2), "attained retirement age",
    # "prior to the month in which such individual attained age 70".
    # 402(w)(2)(B)(i), "fully insured individual". Check quarter by quarter
    # only if the record is still short at FRA. ecfr_20cfr404_subpart_b.xml
    # 404.145, "first day of the calendar quarter".
    start = fra(person.birth)
    end = person.death or person.claim
    window = gross.delayed_credit_window_months(cohort(person.birth), PARAMS)
    # ssa_act_202_215_excerpts.txt 202(e)(2)(C), "include any month in
    # the months of the calendar year in which he died, prior to the month".
    # Act §202(w)(3), piaparms.cpp:1019–1065. For living workers, defer
    # this year's increments to January unless the worker reaches 70.
    if not person.death and person.benefit < attained(person.birth, 840):
        end = min(end, date(person.benefit.year, 1, 1))
    end = min(shift(start, window), shift(end, 0))
    if start >= end:
        return 0
    worker = replace(person, death=None, claim=end, benefit=end, relatives=())

    def insured_at(when):
        # 404.145. Compare the actual engine decision at each search probe.
        try:
            decision = insurance_status(worker, at=when)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Unreadable search quarters at {when}") from exc
        if decision != wage.insurance(replace(person, death=None, claim=when)):
            raise ValueError(f"Search quarters or insured status at {when}")
        return decision[0]["fully"]

    if insured_at(start):
        return distance(start, end)
    # After 62 the required count is fixed. Search quarter starts for
    # the first insured date without rechecking every intervening month.
    quarter = shift(start, 3 - (start.month - 1) % 3)
    lo, hi = 0, max(0, (distance(quarter, end) + 2) // 3)
    while lo < hi:
        middle = (lo + hi) // 2
        if insured_at(shift(quarter, 3 * middle)):
            hi = middle
        else:
            lo = middle + 1
    return max(0, distance(shift(quarter, 3 * lo), end))


@lru_cache(maxsize=4096)
def coverage_year(year, dollars):
    observed = coverage.EarningsProvenance.OBSERVED
    if year < 1951:
        return coverage.CoverageYear(observed, qc_quarters=(False,) * 4)
    if year < 1978:
        return coverage.CoverageYear(observed, quarterly_wages=(Fraction(dollars, 4),) * 4)
    return coverage.CoverageYear(observed, wages=Fraction(dollars))


def insurance(person, at=None):
    flags, _ = insurance_status(person, at)
    return any(flags.values())


def insurance_status(person, at=None):
    check_years(person)
    # ecfr_20cfr404_subpart_b.xml 404.110, .120, .130, "fully insured",
    # "currently insured" (child claims), "insured for disability".
    # No prior periods, noncitizen conditions, or already established freeze.
    when = at or shift(person.death or person.onset or person.claim, 0)
    observed = coverage.EarningsProvenance.OBSERVED
    worker = coverage.Person(
        person.birth,
        coverage.Sex(person.sex),
        person.death,
        person.onset,
        prior_disability_periods_provenance=observed,
        current_disability_period_established=False,
        current_disability_period_provenance=observed,
        sspa211_applies=False,
        sspa211_provenance=observed,
    )
    # ecfr_20cfr404_subpart_b.xml 404.143(a)-(b), "total wages paid"
    # in the calendar year, assign to "Give you fully or currently insured status".
    years = {
        y: coverage_year(y, person.earnings.get(y, 0))
        for y in range(max(1937, person.birth.year), when.year + 1)
    }

    counts = {}

    def test(name):
        decision = coverage.insured_status(worker, years, when, test=coverage.InsuredTest(name))
        # Observed earnings give exact counts, restricted to quarters already begun.
        if decision.qcs_by_year.keys() != years.keys():
            raise ValueError("incomplete annual coverage history")
        for year, (low, high) in decision.qcs_by_year.items():
            if low != high or counts.setdefault(year, low) != low:
                raise ValueError("indeterminate quarters of coverage")
        return getattr(decision, name).insured

    flags = {"disability": test("disability")} if person.onset else {"fully": test("fully")}
    if person.death:
        flags["currently"] = test("currently")
    return flags, counts


def beneficiary(index, member, inherited):
    role = member.relationship
    kwargs = {}
    if role in ("spouse", "divorced"):
        kwargs["reduction_months"] = reduction(member.birth, member.start)
        if role == "divorced":
            kwargs.update(child_in_care=False, first_entitlement_child_in_care=False)
    # lii_usc_402_415_excerpts.txt 402(q)(5)(A), "in his or her care".
    # ecfr_20cfr_404_410.xml (c), "from age 60 through full retirement age".
    # poms_rs_00615_310.html, "DWB are reduced by 28.5 percent" from 1/84.
    if "widow" in role:
        kwargs.update(child_in_care=False, original_benefit_basis=inherited)
        if role != "disabled_widow":
            period = gross.widow_reduction_period_months(member.birth)
            early = distance(member.start, attained(member.birth, 720 + period))
            kwargs.update(reduction_months=max(0, early), reduction_period_months=period)
    return gross.Beneficiary(str(index), ROLES[role], birth_year=cohort(member.birth), **kwargs)


def dollars(amount):
    cents = amount * 100
    if int(cents) != cents:
        raise ValueError("Sub-cent engine amount")
    return f"{int(cents) // 100}.{int(cents) % 100:02d}"


def recomputation_steps(person, year, params, history_colas, undo_correction=False):
    # ecfr_20cfr_404_281.xml "do not use your earnings in the year you
    # become entitled" in the initial computation. Keep original factors.
    dates = computation_dates(person)
    basis = recompute.RecomputationBasis(
        year,
        statutory_aime.indexing_year(**dates),
        statutory_aime.benefit_computation_years(**dates),
        recompute.eligibility_bend_points(year, params),
        month(person.claim),
    )
    history = {y: person.earnings.get(y, 0) for y in range(1951, person.benefit.year)}
    initial = {y: a for y, a in history.items() if y < person.claim.year}
    aime = statutory_aime.aime(initial, params=params, **dates)
    original = Fraction(str(benefits.pia(aime, year, params)))
    years = tuple(range(person.claim.year, person.benefit.year))
    colas = applicable(year, person.claim, history_colas, undo_correction)
    claim = {
        "year": person.claim.year,
        "month": person.claim.month,
        "aime": aime,
        "base": dollars(original),
        "pia": dollars(gross.increase_by_colas(original, colas)),
    }
    if not undo_correction:
        return claim, recompute.recompute_sequence(
            basis, history, years, original, params, history_colas
        )
    # RS 00601.122. Carry the accepted base across the July 2001 correction.
    earlier = tuple(y for y in years if y < 2001)
    steps = recompute.recompute_sequence(
        basis, history, earlier, original, params, original_rates(history_colas)
    )
    balance = steps[-1].eligibility_pia_in_force if steps else original
    return claim, steps + recompute.recompute_sequence(
        basis, history, years[len(earlier) :], balance, params, history_colas
    )


def original_rates(history):
    return {**history, 1999: history[1999] - Fraction(1, 10)}


def applicable(year, day, history, undo_correction):
    if undo_correction and day < date(2001, 7, 1):
        history = original_rates(history)
    return gross.applicable_cola_percents(year, month(day), history)


def recomputed(steps, colas, trial_base):
    base = steps[-1].eligibility_pia_in_force if trial_base is None else trial_base
    return gross.increase_by_colas(base, colas)


def january(step, carried=None):
    decision = step.decision
    candidate = step.candidate_eligibility_pia
    base, paid = step.eligibility_pia_in_force, decision.pia_in_force
    previous, increase = decision.pia_of_record, decision.increase
    if carried is not None:
        # RS 00605.501A. Waive only the $1 minimum, keeping the engine's
        # earnings decision and the balance carried by this trial.
        base, previous = carried
        paid = previous
        increase = decision.candidate_pia - previous
        if decision.has_earnings:
            base, paid = candidate, decision.candidate_pia
    return {
        "year": step.effective_month.year,
        "month": step.effective_month.month,
        "earnings_year": step.earnings_year,
        "aime": step.aime,
        "candidate_base": dollars(candidate),
        "base": dollars(base),
        "pia": dollars(decision.candidate_pia),
        "recomputed": dollars(paid),
        "previous": dollars(previous),
        "increase": dollars(increase),
    }


def calculate(
    person,
    family,
    *,
    params=PARAMS,
    history_colas=COLAS,
    inherit=True,
    accept_small=False,
    undo_correction=False,
):
    check_years(person)
    year = eligibility(person)
    dates = computation_dates(person)
    aime = statutory_aime.aime(base_years(person), params=params, **dates)
    pia = Fraction(str(benefits.pia(aime, year, params)))
    # lii_usc_402_415_excerpts.txt 415(i)(2)(A), "effective with the month
    # of December" and "without regard to the time of entitlement".
    payment = month(person.benefit)
    colas = applicable(year, person.benefit, history_colas, undo_correction)
    if family == "recompute":
        amounts = {"pia": dollars(gross.increase_by_colas(pia, colas))}
        initial, steps = recomputation_steps(person, year, params, history_colas, undo_correction)
        amounts["annual"] = [initial]
        trial_base = Fraction(initial["base"]) if accept_small else None
        for step in steps:
            if not hasattr(step, "decision"):
                amounts["annual"].append(None)
                continue
            carried = None
            if trial_base is not None:
                day = date(step.effective_month.year, 1, 1)
                past = applicable(year, day, history_colas, undo_correction)
                carried = trial_base, gross.increase_by_colas(trial_base, past)
            item = january(step, carried)
            if accept_small:
                trial_base = Fraction(item["base"])
            amounts["annual"].append(item)
        amounts["recomputed"] = dollars(recomputed(steps, colas, trial_base))
        return amounts

    retired = person.kind == "retirement"
    early = reduction(person.birth, person.claim) if retired else 0
    credits = credit_months(person) if not person.onset else 0
    birth = cohort(person.birth)
    record = gross.WorkerRecord(
        gross.FamilyKind(person.kind),
        year,
        pia,
        colas,
        aime,
        month(person.claim) if person.onset else None,
        early,
        credits if retired else 0,
        birth,
    )
    state = gross.record_state(record, params)
    inherited = None
    if person.death:
        # poms_rs_00615_710.html, "Include the DRCs" in original benefit.
        state = replace(state, widow_drc_savings_clause=False)
        if credits and inherit and any("widow" in m.relationship for m in person.relatives):
            base, inherited = gross.worker_age_adjusted(state.pia, 0, credits, birth, params)
            if base != state.pia:
                raise ValueError("Unexpected survivor credit base")
    members = [beneficiary(i, m, inherited) for i, m in enumerate(person.relatives)]
    result = gross.family_benefits(
        state, members, payment_month=payment, params=params, standalone=True
    )
    if state.worker is not None and state.worker.pia != state.pia:
        raise ValueError("Worker and record PIAs disagree")
    if (result.pia, result.family_maximum) != (state.pia, state.family_maximum):
        raise ValueError("Family result disagrees with record")
    exact = {
        "aime": aime,
        "base": dollars(pia),
        "payment_month": date(result.payment_month.year, result.payment_month.month, 1).isoformat(),
        "available": dollars(result.available_for_auxiliaries),
        "original": dollars(result.total_original_benefits),
        "subject": dollars(result.subject_total),
        "total": dollars(result.record_total),
        "whole_total": dollars(result.record_total_whole_dollars),
        "worker_factor": str(result.worker_age_reduction_factor),
    }
    amounts = {
        "pia": dollars(result.pia),
        "maximum": dollars(result.family_maximum),
        "exact": exact,
    }
    if not person.death:
        exact["worker"] = dollars(result.worker_benefit)
        amounts["worker"] = dollars(result.whole_dollar_worker)
    elif result.worker_benefit is not None or result.whole_dollar_worker is not None:
        raise ValueError("Unexpected survivor worker payment")
    for member, row in zip(members, result.beneficiaries, strict=True):
        if row.beneficiary_id != member.beneficiary_id or row.role != member.role:
            raise ValueError("Unexpected beneficiary")
        if (
            row.own_benefit is not None
            or row.whole_dollar_own is not None
            or row.deduction
            or row.reserved_work_deduction
        ):
            raise ValueError("Unexpected other payment or deduction")
        key = row.beneficiary_id + "."
        amounts[key + "full"] = dollars(row.original_benefit)
        amounts[key + "paid"] = dollars(row.whole_dollar_auxiliary)
        exact[key + "standard"] = dollars(row.standard_rate)
        exact[key + "rate"] = dollars(row.family_maximum_rate)
        exact[key + "counted"] = dollars(row.counted_against_maximum)
        exact[key + "factor"] = str(row.age_reduction_factor)
        exact[key + "adjusted"] = dollars(row.age_adjusted_rate)
        exact[key + "paid"] = dollars(row.auxiliary_payable)
    return amounts
