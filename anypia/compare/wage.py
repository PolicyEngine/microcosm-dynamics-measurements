"""Independent reconstruction from SSA's printed wage AIME and source tables."""

import re
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction as F
from math import ceil
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "vendor/oactobjs32"
DATA = (VENDOR / "piadata/awbidtnf.cpp").read_text()
HEADER = (VENDOR / "include/piaparms.h").read_text()
PARMS = (VENDOR / "piadata/piaparms.cpp").read_text()


def series(name, first):
    block = DATA.split(name + "Data[] = {")[1].split("}")[0]
    return dict(enumerate(map(F, block.split(",")), first))


NAWI, BASE, OLD_BASE, COLAS = (
    series("fq", 1937),
    series("baseOasdi", 1937),
    series("base77", 1937),
    series("cpiinc", 1951),
)
CORRECTED = int(re.search(r"YEAR1999 = (\d+)", HEADER)[1])
DELTA = F(re.search(r"applyCola\(pia, getCpiinc\(YEAR1999\) \+ ([\d.]+)", PARMS)[1])
MONTH, YEAR = map(int, re.search(r"::amend01 = DateMoyr\((\d+), (\d+)\)", PARMS).groups())
REVISED = {**COLAS, CORRECTED: COLAS[CORRECTED] + DELTA}
# qcamt.cpp: project from the 1978 amount, never decrease.
QC = {}
for y in range(1978, max(BASE) + 1):
    QC[y] = max(QC.get(y - 1, 0), 10 * int((250 * NAWI[y - 2] / NAWI[1976] + F("4.99")) / 10))


def effective_rates(benefit):
    return COLAS if date(CORRECTED, 12, 1) <= benefit < date(YEAR, MONTH, 1) else REVISED


def month(d):
    return d.year * 12 + d.month - 1


def born(d):
    return month(d) - (d.day == 1)


def eligibility(p):
    year = born(p.birth) // 12 + 62
    event = p.death or p.onset
    return min(year, event.year) if event else year


def fra(year):
    return 780 + 2 * (min(6, max(0, year - 1937)) + min(6, max(0, year - 1954)))


def quarters(year, wages):
    # 20 CFR 404.141, .143. Equal quarterly wages through 1977.
    if year < 1978:
        return 4 if wages >= 200 else 0
    return min(4, wages // QC[year])


def required(p):
    # 404.110, .132. Elapsed years after 1950 and age 21, before the event or 62.
    return min(40, max(6, eligibility(p) - max(1951, born(p.birth) // 12 + 22)))


def insurance(p):
    # 404.143–146. Assign annual QCs to the most favorable quarters in each window.
    end = month(p.death or p.onset or p.claim) // 3 + 1
    counts = {
        y: min(quarters(y, p.earnings.get(y, 0)), end - 4 * y)
        for y in range(max(1937, p.birth.year), (end - 1) // 4 + 1)
    }

    def count(start):
        return sum(
            min(n, min(end, 4 * y + 4) - max(start, 4 * y))
            for y, n in counts.items()
            if 4 * y + 4 > start
        )

    fully = count(0) >= required(p)
    if p.onset:
        # 404.130(b)–(c). Before 31, count quarters after the age-21 quarter.
        span = end - 1 - (born(p.birth) // 3 + 84)
        recent = count(end - 40) >= 20 or (
            span < 40 and count(end - max(12, span)) >= max(6, span // 2)
        )
        return {"disability": fully and recent}, counts
    flags = {"fully": fully}
    if p.death:
        flags["currently"] = count(end - 13) >= 6  # 404.120
    return flags, counts


def delayed(p):
    # 404.110, .143, .145. After age 62 the required count is fixed.
    birth = born(p.birth)
    year = birth // 12
    start, end = birth + fra(year), min(birth + 840, month(p.death or p.claim))
    if not p.death and month(p.benefit) < birth + 840:
        end = min(end, p.benefit.year * 12)
    if end <= start:
        return 0
    needed = required(p)
    for y, amount in sorted(p.earnings.items()):
        if y * 12 >= end:
            break
        earned = quarters(y, amount)
        if earned >= needed:
            first = max(start, y * 12 + 3 * (needed - 1))
            # piaparms.cpp retCredit, for the post-1978 eligibility cohorts.
            return max(0, end - first) * F(6 + min(10, max(0, (year - 1923) // 2)), 2400)
        needed -= earned
    return 0


def dime(value):
    return F(int(value * 10), 10)


def money(value):
    cents = value * 100
    if int(cents) != cents:
        raise ValueError("Sub-cent award")
    return f"{int(cents) // 100}.{int(cents) % 100:02d}"


def brackets(amount, points, rates):
    total = 0
    previous = 0
    for point, percent in zip((*points, amount), rates, strict=True):
        total += max(0, min(amount, point) - previous) * percent
        previous = point
    return dime(F(total, 100))


def scaled(year, *points):
    ratio = NAWI[year - 2] / NAWI[1977]
    return [int(p * ratio + F(1, 2)) for p in points]


def end_year(p):
    return p.benefit.year + (p.benefit.month == 12)


def increase(person, year, pia, aime=None, rates=None, through=None):
    maximum = brackets(pia, scaled(year, 230, 332, 433), (150, 272, 134, 175))
    if person.onset:
        maximum = dime(max(pia, min(pia * F(3, 2), aime * F(85, 100))))
    rates = rates or effective_rates(date(through, 1, 1) if through else person.benefit)
    end = through or end_year(person)
    for y in range(year, end):
        pia = dime(pia * (1 + rates[y] / 100))
        maximum = dime(maximum * (1 + rates[y] / 100))
    return pia, maximum


def ordinary(person, year, aime, rates=None, through=None):
    # WageInd.cpp:137-161, PiaMethod.cpp:382-463.
    if year < 1983:
        # BenefitAmount.cpp:14–52 rounds the initial amount up before 1983.
        raise ValueError("Downward PIA rounding requires eligibility in 1983 or later")
    pia = brackets(aime, scaled(year, 180, 1085), (90, 32, 15))
    return increase(person, year, pia, aime, rates, through)


def indexed(p, unrounded=False, *, exact=False):
    # 415(b)(2), 404.211(d), WageIndGeneral.cpp:120–157. Round each
    # capped year before ranking. The alternative retains binary64 values.
    benchmark = eligibility(p) - 2
    last = p.death.year if p.death else p.benefit.year - 1
    values = {}
    for y, amount in p.earnings.items():
        if y > last:
            continue
        amount = min(amount, BASE[y])
        if y < benchmark:
            if unrounded and exact:
                amount = amount * NAWI[benchmark] / NAWI[y]
            elif unrounded:
                amount = float(amount) * float(NAWI[benchmark]) / float(NAWI[y])
            else:
                amount = F(int(amount * NAWI[benchmark] / NAWI[y] * 100 + F(1, 2)), 100)
        values[y] = amount
    elapsed = eligibility(p) - max(1951, born(p.birth) // 12 + 22)
    count = max(2, elapsed - (min(5, elapsed // 5) if p.onset else 5))
    total = sum(sorted(values.values(), reverse=True)[:count])
    return values, 12 * count, int(total / (12 * count))


def years_of_coverage(p):
    last = p.death.year if p.death else p.benefit.year - 1
    return sum(
        100 * a >= OLD_BASE[y] * (25 if y < 1991 else 15)
        for y, a in p.earnings.items()
        if y <= last
    )


def minimum(p):
    # SpecMin.cpp, piaparmsLC.cpp:1108–1154. Pay $11.50 per year 11 through 30.
    covered = years_of_coverage(p)
    pia = F(23, 2) * min(20, max(0, covered - 10))
    maximum = F(ceil(pia * 15), 10)
    rates = effective_rates(p.benefit)
    for y in range(1979, end_year(p)):
        # BenefitAmount.cpp rounds up through 1981. applyColaMfb has a 150% floor.
        rounding = ceil if y < 1982 else int
        factor = 1 + rates[y] / 100
        pia = F(rounding(pia * factor * 10), 10)
        maximum = F(rounding(max(maximum * factor * 10, pia * 15)), 10)
    return pia, maximum


def old_pia(a):
    # OldPia.cpp:74–189,225–465. December 1978 table for the transitional
    # comparison, including the downward extension for eligibility after 1981.
    if a <= 75:
        return F(ceil(F(1218 * a, 76)), 10)

    def raise_by(pia, year):
        # BenefitAmount.cpp:35–51. Through 1972 disregard less than half a cent.
        dimes = pia * (100 + COLAS[year]) / 10
        return F(ceil(dimes - (F(49, 1000) if year <= 1972 else 0)), 10)

    if a <= 553:
        amount = (349 + 55 * a) * 100 if a <= 84 else 5885 * min(a, 110) + 2140 * max(0, a - 110)
        pia = 159 if a == 553 else max(40, (amount + 5000) // 10000)
        pia = pia + 4 if a < 95 else raise_by(pia, 1965) if a <= 403 else pia + 9
        pia = max(55, raise_by(pia, 1968))
    elif a <= 651:
        pia = (1900980 + 2843 * (a - 550)) // 10000
    if a <= 651:
        pia = raise_by(max(64, raise_by(pia, 1970)), 1971)
    elif a <= 656:
        pia = F("275.8" if a == 652 else "276.6")
    else:
        pia = (a + 4) // 5 + F("145.4")
    pia = raise_by(pia, 1972) if a <= 750 else (a + 4) // 5 + F("204.5")
    pia = raise_by(pia, 1974) if a <= 1000 else (min(a, 1100) + 4) // 5 + 249
    for year in range(1975, 1979):
        # Extend the table by $1 per $5 of AME up to that year's wage base.
        prior = int(BASE[year - 1]) // 12
        ceiling = int(BASE[year]) // 12 if year < 1978 else a
        pia = raise_by(pia + max(0, (min(a, ceiling) - prior + 4) // 5), year)
    return pia


def other_amounts(p, before, minimum_pia, nonfreeze):
    # OnePage.cpp:98–138,171–184. With no prior disability or earnings
    # after onset the non-freeze computation has the same base years.
    year = eligibility(p)
    indexed_years, months, _ = indexed(p)
    total = sum(sorted(indexed_years.values(), reverse=True)[: months // 12])
    dividends = [[money(total), months]]
    pias = {"Special Minimum": money(minimum_pia)}
    if nonfreeze is not None:
        pias["Wage-Indexed Formula Non-Freeze (1977 Act)"] = money(nonfreeze)
    # TransGuar.cpp:74–79 prints the method for a pre-1979 record even
    # without positive wages. Eligibility for the award is checked separately.
    if not p.onset and not before and 1979 <= year < 1984 and min(p.earnings) < 1979:
        wages = [min(a, BASE[y]) for y, a in p.earnings.items() if y < year]
        total = sum(sorted(wages, reverse=True)[: months // 12])
        dividends.insert(0, [money(total), months])
        pia = old_pia(int(total // months))
        pias["Transitional Guarantee (1977 Act)"] = money(increase(p, year, pia)[0])
    return {"dividends": dividends, "pias": pias, "coverage_years": years_of_coverage(p)}


def widow_pia(p, m):
    # RS 00615.302, ReindWid.cpp, piacal.cpp:1750. Retain the worker's divisor.
    birth = born(m.birth) // 12
    first = max(birth + 50, m.onset.year) if m.onset else birth + 60
    if max(p.death.year, m.start.year if m.onset else first) < 1985:
        return 0
    cohort = born(p.birth) // 12
    year = min(cohort + 62, max(p.death.year, first))
    n = max(2, eligibility(p) - max(1951, cohort + 22) - 5)
    cents = []
    for y, amount in p.earnings.items():
        if y <= p.death.year:
            ratio = NAWI[year - 2] / NAWI[y] if y < year - 2 else 1
            cents.append(int(min(amount, BASE[y]) * ratio * 100 + F(1, 2)))
    aime = sum(sorted(cents, reverse=True)[:n]) // (1200 * n)
    return ordinary(p, year, aime)[0]


def survivors(p, base, reindex):
    pia, maximum = F(base["pia"]), F(base["maximum"])
    widows = {}
    if reindex:
        for i, m in enumerate(p.relatives):
            if "widow" in m.relationship and (full := widow_pia(p, m)) > pia:
                widows[i] = full
    return {
        "pia": base["pia"],
        "insured": base["insured"],
        **family(p, pia, maximum, widows=widows),
    }


def reindex_allowed(method):
    # RS 00615.302 B.1. The winning death PIA must use a 1977 amendment method.
    return method in {"L", "O", "S"}


def winner(p, pia, maximum, transitional):
    # PiaCal::setHighPia. Select the amount and method together.
    minimum_pia, minimum_max = minimum(p)
    if minimum_pia > pia:
        # PiaMethod.cpp:399. The disability maximum has the winning PIA as a floor.
        limit = max(maximum, minimum_pia) if p.onset else minimum_max
        return "C", minimum_pia, limit, pia, minimum_pia
    return "N" if transitional is not None else "L", pia, maximum, None, minimum_pia


def award(p, aime, transitional=None):
    """Reconstruct the printed family and identify the methods needed to explain it."""
    year = eligibility(p)
    adjusted = p.birth - timedelta(days=1)
    before = p.death and (p.death.year - 62, p.death.month, p.death.day) < (
        adjusted.year,
        adjusted.month,
        adjusted.day,
    )
    pia, maximum = ordinary(p, year, aime)
    if transitional is not None:
        if not (
            1979 <= year <= 1983
            and not p.onset
            and not before
            and any(y < 1979 and a > 0 for y, a in p.earnings.items())
        ):
            return None
        # TransGuar.cpp:113–121. Take exactly pia and maximum from SSA. Reverse
        # the COLAs to check that both can come from the same initial PIA.
        pair = tuple(map(F, transitional))
        initial = pair[0]
        for y in reversed(range(year, end_year(p))):
            initial = F(ceil(initial * 10 / (1 + effective_rates(p.benefit)[y] / 100)), 10)
        if pair[0] <= pia or dime(pair[0]) != pair[0] or increase(p, year, initial) != pair:
            return None
        pia, maximum = pair
    flags, _ = insurance(p)
    nonfreeze = None
    if p.onset:
        # 20 CFR 404.130(b)–(c), .131(a)–(b), .132(a), .315(a)(4) and
        # RS 00301.120 A.3, B. Without the freeze, test disability insurance
        # at the first full month of disability, when the waiting period starts.
        start = month(p.onset) + (p.onset.day != 1)
        waiting = date(start // 12, start % 12 + 1, 1)
        if insurance(replace(p, onset=waiting))[0]["disability"]:
            nonfreeze = pia
    method, pia, maximum, support, minimum_pia = winner(p, pia, maximum, transitional)
    expected = {"insured": any(flags.values()), "pia": money(pia), "maximum": money(maximum)}
    if p.death:
        expected = survivors(p, expected, before and reindex_allowed(method))
        codes = ["W" if F(expected[f"{i}.full"]) > pia else method for i in range(len(p.relatives))]
    else:
        expected.update(family(p, pia, maximum, support=support))
        codes = [method] * (1 + len(p.relatives))
    exact = expected.pop("exact")
    if not p.death:
        expected["worker_exact"] = exact["worker"]
    expected.update(other_amounts(p, before, minimum_pia, nonfreeze))
    return method, codes, expected


def auxiliary_factor(member):
    widow = "widow" in member.relationship
    birth = born(member.birth)
    age = month(member.start) - birth
    full = fra(birth // 12 - 2 * widow)
    n = max(0, full - age)
    if widow:
        return 1 - F(285, 1000) * min(1, F(n, full - 720))
    if member.relationship in ("spouse", "divorced"):
        return 1 - F(min(n, 36), 144) - F(max(0, n - 36), 240)
    return 1


def januaries(p):
    return list(range(p.claim.year + 1, p.benefit.year + 1))


def alternative(person, aime, rules=(), history=None):
    """Use only the person's facts, SSA's AIMEs and the selected rules."""
    if aime is None:
        return None
    year = eligibility(person)
    revised = "original_cola" in rules
    rates = REVISED if revised else effective_rates(person.benefit)
    pia, maximum = ordinary(person, year, aime, rates)
    flags, _ = insurance(person)
    result = {"insured": any(flags.values()), "pia": money(pia)}
    if history is None:
        credit = delayed(person) if person.death and "no_inheritance" in rules else 0
        result.update(family(person, pia, maximum, credit=credit))
        result["exact"].update(aime=aime, base=money(ordinary(person, year, aime, through=year)[0]))
        return result

    years = [person.claim.year, *januaries(person)]
    if not history or [y for y, _ in history] != years or history[-1][1] != aime:
        return None
    # RS 00605.501A. Compare both bases with COLAs through the same January.
    balance = history[0][1]
    claim_rates = REVISED if revised else effective_rates(person.claim)
    through = person.claim.year + (person.claim.month == 12)
    annual = [
        {
            "year": person.claim.year,
            "month": person.claim.month,
            "aime": balance,
            "base": money(ordinary(person, year, balance, through=year)[0]),
            "pia": money(ordinary(person, year, balance, claim_rates, through)[0]),
        }
    ]
    for january, candidate in history[1:]:
        if candidate < balance:
            return None
        then = REVISED if revised else effective_rates(date(january, 1, 1))
        new, old = (ordinary(person, year, a, then, january)[0] for a in (candidate, balance))
        earned = person.earnings.get(january - 1, 0)
        accept = "small_increase" not in rules or (earned and new - old >= 1)
        if accept:
            balance = candidate
        annual.append(
            {
                "year": january,
                "month": 1,
                "earnings_year": january - 1,
                "aime": candidate,
                "candidate_base": money(ordinary(person, year, candidate, through=year)[0]),
                "base": money(ordinary(person, year, balance, through=year)[0]),
                "pia": money(new),
                "recomputed": money(new if accept else old),
                "previous": money(old),
                "increase": money(new - old),
            }
        )
    final = ordinary(person, year, balance, rates)[0]
    return dict(result, recomputed=money(final), annual=annual)


def family(person, pia, maximum, *, credit=0, support=None, widows=None):
    exact = {"payment_month": person.benefit.isoformat(), "worker_factor": "1"}
    result = {"maximum": money(maximum), "exact": exact}
    worker = 0
    if not person.death:
        birth = born(person.birth)
        n = 0 if person.onset else max(0, birth + fra(birth // 12) - month(person.claim))
        factor = 1 - F(min(n, 36), 180) - F(max(0, n - 36), 240)
        exact["worker_factor"] = str(factor)
        if not person.onset:
            factor += delayed(person)
        # piacal.cpp:139–145,336–345. Only the support PIA earns delayed credits.
        worker = dime(
            max(pia, support * factor) if support is not None and factor > 1 else pia * factor
        )
        exact["worker"] = money(worker)
        result["worker"] = money(int(worker))
    fulls = []
    for i, member in enumerate(person.relatives):
        share = F(1, 2)
        if person.death:
            share = 1 + credit if "widow" in member.relationship else F(3, 4)
        fulls.append(widows[i] if widows and i in widows else dime(share * pia))

    # RS 00615.756. Share one pool before age reductions. Divorced
    # beneficiaries are outside the maximum. No dual entitlement or deductions.
    reserve = 0 if person.death else pia
    pool = maximum - reserve
    total = sum(
        v for v, m in zip(fulls, person.relatives, strict=True) if "divorced" not in m.relationship
    )
    ratio = min(1, pool / total) if total else 1
    exact.update(available=money(pool), original=money(total))
    paid, whole = worker, int(worker)
    for i, (full, member) in enumerate(zip(fulls, person.relatives, strict=True)):
        key = f"{i}."
        outside = "divorced" in member.relationship
        rate = full if outside else dime(full * ratio)
        counted = 0 if outside else rate
        reserve += counted
        factor = auxiliary_factor(member)
        payment = dime(rate * factor)
        exact[key + "standard"] = exact[key + "rate"] = money(rate)
        exact[key + "counted"] = money(counted)
        exact[key + "factor"] = str(factor)
        exact[key + "adjusted"] = exact[key + "paid"] = money(payment)
        result[key + "full"] = money(full)
        result[key + "paid"] = money(int(payment))
        paid += payment
        whole += int(payment)
    exact.update(subject=money(reserve), total=money(paid), whole_total=money(whole))
    return result
