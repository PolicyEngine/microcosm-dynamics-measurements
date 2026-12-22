"""Generated histories. Money is annual wages in dollars, omitted years are zero.

Workers have no prior benefits, disability, self-employment or noncovered pension.
Before 1978 wages are evenly spread across quarters. Relationships are qualifying,
with care only where explicitly specified and no other entitlement.
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from datetime import date, timedelta
from hashlib import sha256
from random import Random
from types import MappingProxyType

from pinned import PARAMS, QC_AMOUNTS, statutory_aime

FAMILIES = ("retired", "retired_family", "survivor", "disabled", "insured", "recompute")
CHANGES = sorted(
    {
        y
        for table in (PARAMS.fra_months_by_birth_year, PARAMS.delayed_credit_by_birth_year)
        for y, _ in table
        if y > 1900
    }
)
LAST = date(2024, 12, 1)


@dataclass(frozen=True, slots=True)
class Claim:
    relationship: str
    birth: date
    start: date
    onset: date | None = None


@dataclass(frozen=True, slots=True)
class Person:
    birth: date
    sex: str
    earnings: Mapping[int, int]
    claim: date  # first family claim for survivors
    benefit: date
    relatives: tuple[Claim, ...] = ()
    death: date | None = None
    onset: date | None = None

    def __post_init__(self):
        object.__setattr__(self, "earnings", MappingProxyType(dict(self.earnings)))
        object.__setattr__(self, "relatives", tuple(self.relatives))

    def __deepcopy__(self, memo):
        return replace(self, relatives=tuple(replace(m) for m in self.relatives))

    def facts(self):
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        return dict(
            data, earnings=dict(self.earnings), relatives=[asdict(m) for m in self.relatives]
        )

    def fingerprint(self):
        return sha256(json.dumps(self.facts(), sort_keys=True, default=str).encode()).hexdigest()

    @property
    def kind(self):
        return "survivor" if self.death else "disability" if self.onset else "retirement"


def shift(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


def distance(start, end):
    return (end.year - start.year) * 12 + end.month - start.month


def attained(birth, months):
    # ecfr_20cfr404_subpart_b.xml, "on the day before your birthday".
    return shift(birth - timedelta(days=1), months)


def cohort(birth):
    return attained(birth, 0).year


def fra(birth):
    # poms_rs_00615_004.html, "find the row for the claimant's date of birth".
    return attained(birth, PARAMS.fra_months(cohort(birth)))


def first_month(birth):
    # poms_rs_00615_015.html, "age 62 throughout the entire month".
    return shift(birth, 62 * 12 + (birth.day > 2))


def birth_date(year, rng):
    month = rng.choice([1, 1, 12, rng.randint(2, 11), rng.randint(2, 11)])
    return date(year, month, rng.choice([1, 2, 1, 2, rng.randint(3, 28)]))


def retirement(year, i, rng):
    if i < 42:
        birth = birth_date(year - 62, rng)
        if cohort(birth) < 1921 or first_month(birth).year != year:
            birth = birth.replace(day=2)
        return birth, first_month(birth)
    age = rng.choice(["first", "first", "before", "fra", 70, 70, rng.randint(62, 73)])
    if i < 54:
        birth = birth_date(1930, rng).replace(day=2)
        return birth, attained(birth, 12 * (62 + i - 42))
    if i % 2:
        y = CHANGES[(i // 2) % len(CHANGES)]
        birth = birth_date(y, rng)
        if cohort(birth) != y:
            birth = birth.replace(day=2)
    else:
        years = {"first": 62, "before": 66, "fra": 66}.get(age, age)
        birth = birth_date(max(1922, year - years), rng)
    if age == "first":
        claim = first_month(birth)
    elif age in ("before", "fra"):
        claim = shift(fra(birth), -int(age == "before"))
    else:
        claim = attained(birth, age * 12 + (0 if age == 70 else rng.randrange(12)))
    return birth, max(first_month(birth), claim)


def event_dates(kind, year, i, rng):
    if kind == "retirement":
        birth, claim = retirement(year, i, rng)
        return birth, claim, None, None
    if 54 <= i < 54 + len(CHANGES) and kind in ("disability", "survivor"):
        y = CHANGES[i - 54]
        year = min(2024, max(1983, y + 58))
        birth = birth_date(y, rng).replace(day=2)
        if kind == "disability":
            onset = date(year, 1, 1)
            return birth, shift(onset, 5), None, onset
        death = date(year, 4, 1)
        return birth, death, death, None
    if kind == "disability":
        age = rng.choice([25, 29, 31, 45, 55, 60, 62, 63])
        birth = birth_date(max(1922, year - age), rng)
        onset = date(year, rng.randint(1, 6), rng.choice([1, 2, 15]))
        # ecfr_20cfr404_315.xml, "5 full consecutive months".
        return birth, shift(onset, 5 + (onset.day != 1)), None, onset
    age = rng.choice([39, 51, 57, 61, 62, 63, 64, 66, 68, 71])
    birth = birth_date(max(1922, year - age), rng)
    death = date(year, rng.randint(1, 12), rng.choice([1, 2, 15]))
    lag = rng.choice([0, 0, 0, 12, 48, 96]) if i >= 42 else 0
    return birth, min(shift(death, lag), LAST), death, None


def payment(claim, end, year, i, rng, later):
    if later and i < 41:
        return date(claim.year + 1, 1, 1)
    if later:
        return min(LAST, date(claim.year + rng.choice([1, 1, 2, 4]), rng.choice([1, 12, 5]), 1))
    if i < 42 and claim.year <= year:
        return min(date(year, 12, 1), end)
    return min(
        end,
        rng.choice(
            [
                claim,
                date(claim.year, 12, 1),
                date(claim.year + 1, 1, 1),
                shift(claim, rng.randrange(120)),
            ]
        ),
    )


def household(kind, claim, death, rng, insured):
    dead = kind == "survivor"
    roles = (
        ["widow", "divorced_widow", "parent_in_care", "disabled_widow", "children"]
        if dead
        else ["spouse", "divorced", "spouse_in_care", "children"]
    )
    role = "children" if insured else rng.choice(roles)
    n = rng.choice([0, 0, 1, 2, 3, 4])
    if role.endswith("care") or role == "children":
        n = max(1, n)
    if role == "disabled_widow" and claim.year == 1983:
        role = "widow"

    def adult(role):
        if role == "disabled_widow":
            # 404.335(c)(1), no prior entitlement.
            onset = min(shift(claim, -8), shift(death, 84))
            return Claim(role, shift(claim, -54 * 12), claim, onset)
        if role.endswith("care"):
            return Claim(role, shift(claim, -38 * 12), claim)
        age = rng.choice([60 if dead else 62, 63, 65, 66, 70])
        return Claim(role, shift(claim, -12 * age).replace(day=2), claim)

    members = [] if role == "children" else [adult(role)]
    if not insured and "divorced" not in role and rng.randrange(4) == 0:
        members.append(adult("divorced_widow" if dead else "divorced"))
    for j in range(n):
        members.append(Claim("child", shift(death or claim, -(6 + 12 * j)), claim))
    return tuple(members)


def near_threshold(birth, end, kind, rng):
    full = min(40, max(6, min(cohort(birth) + 62, end) - max(1951, cohort(birth) + 22)))
    target = full
    if kind == "survivor" and rng.randrange(2):
        target = 6
    if kind == "disability":
        target = min(20, max(6, 2 * (end - cohort(birth) - 21)))
    count = target + rng.choice([-1, 0, 1])
    wages = {}
    for year in range(end - 1, 1950, -1):
        if not count:
            break
        q = (count % 4 or 4) if year == end - 1 else min(4, count)
        if year < 1978:
            wages[year] = 4000
        else:
            wages[year] = (
                200000
                if q == 4 and rng.randrange(6) == 0
                else q * QC_AMOUNTS[year] + rng.choice([0, 0, 1])
            )
        count -= q
    if kind == "disability" and full > 20:
        for y in range(end - 12, end - 18, -1):
            wages[y] = 12000
    wages[min(wages) - 1] = 0
    return wages


def wages(birth, end, rng):
    mode = rng.randrange(9)
    start = max(1951, birth.year + 18)
    if mode in (0, 1):
        start = max(start, end - rng.randint(7, 19))
    amounts = {}
    for y in range(start, end):
        cap = int(PARAMS.wage_base_for(y))
        if mode == 2:
            amount = int(cap * (0.26 if y <= 1990 else 0.16))
        elif mode == 3:
            amount = cap + 10000
        else:
            amount = rng.randint(300, cap + cap // 3)
            if rng.randrange(9) == 0 and y < end - 6:
                amount = 0
        amounts[y] = amount
    return amounts


def generate(family, count, seed):
    rng = Random(f"{seed}/{family}")
    for i in range(count):
        insured = family == "insured"
        later = family == "recompute"
        kind = {"disabled": "disability", "survivor": "survivor"}.get(family, "retirement")
        if insured:
            kind = ("retirement", "survivor", "disability")[i % 3]
        year = 1983 + (i if i < 42 else rng.randrange(42)) % (41 if later else 42)
        birth, claim, death, onset = event_dates(kind, year, i, rng)
        limit = date(2023 if later else 2024, 12, 1)
        if claim > limit:
            if first_month(birth) > limit:
                birth = birth.replace(year=limit.year - 62, day=2)
            claim = first_month(birth)
        last = min(LAST, shift(fra(birth), -1)) if onset else LAST
        benefit = payment(claim, last, year, i, rng, later)
        if death:
            benefit = min(benefit, shift(death, 12 * 14))
        end = (death or onset or claim).year
        if insured:
            earnings = near_threshold(birth, end, kind, rng)
        else:
            earnings = wages(birth, end, rng)
        if later:
            for y in range(claim.year, benefit.year):
                earnings[y] = rng.choice([500, 1500, 3000, 100000, rng.randint(1, 200000)])
        relatives = ()
        if death or family == "retired_family" or (family == "disabled" and rng.randrange(2)):
            relatives = household(kind, claim, death, rng, insured)
        yield Person(
            birth, rng.choice(["male", "female"]), earnings, claim, benefit, relatives, death, onset
        )


def computation_dates(person):
    return {
        "birth_year": cohort(person.birth),
        "death_year": person.death.year if person.death else None,
        "disability_year": person.onset.year if person.onset else None,
    }


def boundaries(person):
    b, c, m = person.birth, person.claim, person.benefit
    flags = {
        "day_1": b.day == 1,
        "day_2": b.day == 2,
        "jan_1": (b.month, b.day) == (1, 1),
        "jan_2": (b.month, b.day) == (1, 2),
        "december": m.month == 12,
        "january_after": m == date(c.year + 1, 1, 1),
        "claim_year": m.year == c.year,
        "first_month": m == c,
        "above_base": any(a > PARAMS.wage_base_for(y) for y, a in person.earnings.items()),
        "zero": 0 in person.earnings.values(),
        "short": sum(a > 0 for a in person.earnings.values())
        < statutory_aime.benefit_computation_years(**computation_dates(person)),
    }
    if person.death:
        flags.update(
            death_before_62=person.death < attained(b, 744),
            death_between=attained(b, 744) <= person.death < fra(b),
            death_after_fra=person.death >= fra(b),
        )
    flags.update({f"year_{y}": m.year == y for y in range(1983, 2025)})
    flags.update({f"cohort_{y}": cohort(b) == y for y in CHANGES})
    flags.update(
        {
            f"claim_age_{n}": person.kind == "retirement" and distance(attained(b, 0), c) // 12 == n
            for n in range(62, 74)
        }
    )
    for key, when in [
        ("first_62", first_month(b)),
        ("before_fra", shift(fra(b), -1)),
        ("fra", fra(b)),
        ("at_70", attained(b, 840)),
    ]:
        flags[key] = person.kind == "retirement" and c == when
    flags["alone"] = not person.relatives
    for role in (
        "spouse",
        "divorced",
        "spouse_in_care",
        "widow",
        "divorced_widow",
        "parent_in_care",
        "disabled_widow",
        "child",
    ):
        flags[role] = any(m.relationship == role for m in person.relatives)
    flags["four_children"] = sum(m.relationship == "child" for m in person.relatives) == 4
    return flags


def from_dict(data):
    """Read the facts in a minimized example or a result row."""

    def day(value):
        return date.fromisoformat(value) if value else None

    return Person(
        day(data["birth"]),
        data["sex"],
        {int(y): a for y, a in data["earnings"].items()},
        day(data["claim"]),
        day(data["benefit"]),
        tuple(
            Claim(m["relationship"], day(m["birth"]), day(m["start"]), day(m["onset"]))
            for m in data["relatives"]
        ),
        day(data["death"]),
        day(data["onset"]),
    )
