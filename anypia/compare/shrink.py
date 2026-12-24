"""Greedy, deterministic reduction. Every accepted edit survives a new comparison."""

from dataclasses import replace
from datetime import date

from people import distance, first_month, fra


def differences(row):
    def worker_differs(exact, detail):
        # Our recompute path returns no worker benefit. causes.verify_award
        # checks SSA's worker_exact against wage.award.
        ours = (exact or {}).get("worker")
        ssa = (detail or {}).get("worker_exact")
        return ours is not None and ssa is not None and ours != ssa

    keys = [k for k, v in row["ssa"].items() if row["ours"].get(k) != v]
    if worker_differs(row.get("exact"), row.get("detail")):
        keys.append("worker_exact")
    for i, award in enumerate(row.get("annual_ssa", [])):
        ours = row.get("annual_ours", [])
        step = ours[i] if i < len(ours) else None
        amounts = award["amounts"]
        if row["family"] == "recompute":
            amounts = {k: amounts["pia"] for k in (("pia", "recomputed") if i else ("pia",))}
        if step and worker_differs(step.get("exact"), award.get("detail")):
            keys.append(f"{award['date']}.worker_exact")
        for key, amount in amounts.items():
            if not step or step.get(key) != amount:
                keys.append(f"{award['date']}.{key}")
    return sorted(keys)


def signature(row):
    if row["bucket"] == "disagreed":
        return row["cause"]
    if row["bucket"] == "open":
        return (
            row["kind"],
            sorted(set(row["methods"])),
            differences(row),
            row["ours"].get("insured"),
            row["ssa"].get("insured"),
        )


def size(person):
    years = [y for y, a in person.earnings.items() if a]
    return (
        len(person.relatives),
        len(years),
        max(years) - min(years) if years else 0,
        sum(person.earnings.values()),
        distance(person.claim, person.benefit),
    )


def valid(person, family):
    if not person.earnings or not any(person.earnings.values()):
        return False
    if person.kind == "retirement" and person.claim < first_month(person.birth):
        return False
    if person.onset and person.benefit >= fra(person.birth):
        return False
    if person.death and not person.relatives:
        return False
    roles = [m.relationship for m in person.relatives]
    if any(r.endswith("care") for r in roles) and "child" not in roles:
        return False
    if family == "recompute":
        return any(
            person.claim.year <= y < person.benefit.year and a for y, a in person.earnings.items()
        )
    return True


def shrink(person, row, evaluate):
    target = signature(row)
    family = row["family"]
    tries = 0

    def attempt(candidate):
        nonlocal person, row, tries
        if person == candidate or not valid(candidate, family):
            return
        tries += 1
        result = evaluate(candidate, family)
        if signature(result) == target:
            person, row = candidate, result

    for i in reversed(range(len(person.relatives))):
        members = person.relatives
        attempt(replace(person, relatives=members[:i] + members[i + 1 :]))
    for day in (1, 2):
        if day < person.birth.day:
            birth = person.birth.replace(day=day)
            if birth.year > 1921 or (birth.month, day) > (1, 1):
                attempt(replace(person, birth=birth))
    if person.birth.month > 1:
        jan = person.birth.replace(month=1, day=2)
        if person.kind != "disability":
            attempt(replace(person, birth=jan))
    if person.death:
        attempt(replace(person, death=person.death.replace(day=1)))
    if person.onset and person.onset.day > 2:
        attempt(replace(person, onset=person.onset.replace(day=2)))
    for m in (date(person.claim.year + 1, 1, 1), person.claim):
        if m < person.benefit:
            attempt(replace(person, benefit=m))
    if person.kind == "retirement" and not person.relatives:
        jan = date(person.claim.year, 1, 1)
        if jan < person.claim:
            attempt(replace(person, claim=jan))

    def earnings(mapping):
        attempt(replace(person, earnings={y: a for y, a in mapping.items() if a}))

    earnings(person.earnings)
    for width in (16, 8, 4, 2, 1):
        years = sorted(person.earnings)
        for start in range(0, len(years), width):
            drop = years[start : start + width]
            earnings({y: a for y, a in person.earnings.items() if y not in drop})
    years = sorted(person.earnings)
    if len(years) > 1 and years[-1] - years[0] >= len(years):
        earnings({years[-1] - i: person.earnings[y] for i, y in enumerate(reversed(years))})
    for unit in (10000, 1000, 100, 10):
        earnings({y: a // unit * unit for y, a in person.earnings.items()})
    for y in sorted(person.earnings):
        earnings({**person.earnings, y: 0})
        if y in person.earnings:
            amount = person.earnings[y]
            unit = 10 ** (len(str(amount)) - 1)
            earnings({**person.earnings, y: amount // unit * unit})
    return person, row, tries
