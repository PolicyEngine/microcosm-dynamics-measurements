"""Replay one mutation at a time against agreed and explained cases.

A fault counts as caught only if the case is still open after every switch has been
tried with the fault in place. A switch that explains a fault away has a hole.
"""

import argparse
import inspect
import json
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import ceil
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import CodeType, FunctionType, SimpleNamespace
from unittest.mock import patch

import adapter
import causes
import evidence
import wage
from causes import explain
from compare import write
from evidence import printed
from fetch_ours import fetch
from people import FAMILIES, Person, fra, generate, shift
from pinned import (
    COLAS,
    PARAMS,
    benefits,
    cases,
    coverage,
    gross,
    recompute,
    run_cases,
    statutory_aime,
)

CROSSINGS = {"January crosses up": 7780, "January crosses down": 8200}
EARLY_COLA = "1999 at 2.5% before July 2001"
LATE_COLA = "1999 at 2.4% in July 2001"
LATE_START = "1999 at 2.5% in December 1999"
# Only verify_rules opens a $1 conflict. FAULTS omits this one because nothing else can catch it.
UNCHECKED = "skip the rules for uninsured workers"

# Each entry declares one target family. Mutations are ephemeral and single-threaded.
FAULTS = [
    ("engine", "AIME plus one", "retired"),
    ("engine", "PIA minus a dime", "disabled"),
    ("engine", "round paid dollars up", "retired_family"),
    ("engine", "recomputation formula plus $1", "recompute"),
    ("engine", "never accept a yearly increase", "recompute"),
    ("adapter", "one fewer early month", "retired"),
    ("adapter", "omit delayed credits", "retired"),
    ("adapter", "no widow reduction", "survivor"),
    ("adapter", "omit credits for disabled widows", "survivor"),
    ("parameter", "halve taxable bases", "disabled"),
    ("parameter", "zero 1990 COLA", "retired"),
    ("parsed", "PIA plus a cent", "retired"),
    ("parsed", "family full minus a cent", "survivor"),
    ("parsed", "reverse combined flag", "insured"),
    ("adapter", "credits through survivor claim", "survivor"),
    ("parameter", "flat 8% credits", "survivor"),
    ("engine", "truncate recomputation base", "recompute"),
    ("parameter", "default 1999 at 3.5%", "retired"),
    ("parameter", "zero 1983 COLA", "retired"),
    ("parameter", "shared 1999 at 1.5%", "retired"),
    ("engine", EARLY_COLA, "recompute"),
    ("engine", LATE_COLA, "recompute"),
    ("engine", LATE_START, "retired"),
    ("adapter", "widow onset one year early", "survivor"),
    ("engine", "accept every positive gain", "recompute"),
    ("adapter", "currently insured treated as fully insured", "survivor"),
    ("adapter", "move last earnings year in place", "retired"),
    ("parsed", "special minimum payment plus $7", "retired"),
    ("rebuild", "trim earnings in place", "recompute"),
    ("engine", "future wages each January", "recompute"),
    ("parsed", "full benefit as payment", "insured"),
    ("engine", "cap annual credits at three", "insured"),
    ("rebuild", "wrong 1990 coverage threshold", "insured"),
    ("adapter", "keep nonpayable claimants", "survivor"),
    ("rebuild", "withhold reindexing above a special minimum", "survivor"),
    *(("adapter", f"earlier payment in {f}", f) for f in FAMILIES if f != "recompute"),
    ("adapter", "drop claim-year earnings", "recompute"),
    ("engine", "truncate record PIA", "disabled"),
    ("rebuild", "retain L for widow-only minimum", "survivor"),
    ("adapter", "claim as payment month", "retired_family"),
    ("engine", "truncate exact worker payment", "retired"),
    ("engine", "truncate exact auxiliary payment", "survivor"),
    ("adapter", "full household payment plus $1", "survivor"),
    ("engine", "omit age in historical cutoff", "survivor"),
    ("parameter", "adapter wage index plus one cent", "survivor"),
    ("engine", "truncate indexed years before ranking", "survivor"),
    ("engine", "omit first quarter in credit search", "retired"),
    ("rebuild", "allow 1979 transitional wages", "insured"),
    ("rebuild", "lose one minimum year", "retired"),
    *(("parameter", name, "recompute") for name in CROSSINGS),
]


def no_widow_reduction(value):
    if value.role in (gross.Role.WIDOW, gross.Role.SURVIVING_DIVORCED_SPOUSE):
        return replace(value, reduction_months=0)
    return value


def no_disabled_widow_credits(value):
    if value.role is gross.Role.DISABLED_WIDOW:
        return replace(value, original_benefit_basis=None)
    return value


def damage(annual, name, basis, history, year, current, *args, **kwargs):
    step = annual(basis, history, year, current, *args, **kwargs)
    balance = current
    if name == "truncate recomputation base":
        balance = Fraction(int(step.eligibility_pia_in_force))
    elif name == "accept every positive gain" and history[year] and step.decision.increase > 0:
        balance = step.candidate_eligibility_pia
    return SimpleNamespace(
        candidate_eligibility_pia=step.candidate_eligibility_pia,
        eligibility_pia_in_force=balance,
        effective_month=step.effective_month,
        earnings_year=step.earnings_year,
        aime=step.aime,
        decision=step.decision,
    )


def early_onset(p):
    case = adapter.ssa_case(p)
    family = tuple(replace(m, onset=shift(m.onset, -12)) if m.onset else m for m in case.family)
    return replace(case, family=family)


def move_last(p):
    last = max(p.earnings)
    p.earnings[last - 1] = p.earnings.pop(last)
    return adapter.ssa_case(p)


def combined(p):
    flags, counts = adapter.insurance_status(p)
    if p.death:
        flags["fully"] |= flags["currently"]
    return flags, counts


def parsed_fault(name, result):
    if result["status"] != "ran":
        return result
    first = result["benefits"][0]
    if name == "PIA plus a cent":
        key = "primary_insurance_amount"
        result[key] = str(Decimal(result[key]) + Decimal("0.01"))
    elif name == "family full minus a cent":
        for member in result["benefits"]:
            if member["role"] != "worker":
                member["full_benefit"] = str(Decimal(member["full_benefit"]) - Decimal("0.01"))
                break
    elif name == "full benefit as payment":
        for member in result["benefits"]:
            if member["role"] == "family":
                member["benefit"] = member["full_benefit"]
    elif name == "reverse combined flag":
        status = result["insured_status"]
        status["combined"] = not status["combined"]
    elif any(m["method"] == "C" for m in result["benefits"]):
        first["benefit"] = str(Decimal(first["benefit"]) + 7)
    return result


def substitution(module, name, original, replacement):
    """Change one expression inside the pinned calculation, in memory only."""
    function = getattr(module, name)
    source = inspect.getsource(function)
    assert source.count(original) == 1
    edited = compile(source.replace(original, replacement), module.__file__, "exec")
    (body,) = (c for c in edited.co_consts if isinstance(c, CodeType) and c.co_name == name)
    # Keep the defaults, or every call that relies on one fails whatever the change.
    changed = FunctionType(body, vars(module), name, function.__defaults__)
    changed.__kwdefaults__ = function.__kwdefaults__
    return patch.object(module, name, changed)


@contextmanager
def planted(name, person=None):
    """Keep one fault in place, for the comparison and for every switch tried on it."""
    # Both the public helper and recompute's validated helper read these globals.
    if name == EARLY_COLA or name in CROSSINGS:
        change = patch.object(gross, "_DECEMBER_1999_COLA_AS_PAID", Fraction("2.5"))
    elif name == LATE_COLA:
        change = patch.object(gross, "_AS_PAID_1999_MONTHS", ((1999, 12), (2001, 7)))
    elif name == LATE_START:
        change = patch.object(gross, "_AS_PAID_1999_MONTHS", ((2000, 1), (2001, 6)))
    elif name == UNCHECKED:
        check = causes.verify_rules

        def insured_only(person, row, ours, *args):
            if ours["insured"]:
                check(person, row, ours, *args)

        change = patch.object(causes, "verify_rules", insured_only)
    elif name == "full household payment plus $1":

        def full(p, family, **kwargs):
            result = adapter.calculate(p, family, **kwargs)
            if p.relatives == person.relatives:
                result["0.paid"] = adapter.dollars(Fraction(result["0.paid"]) + 1)
            return result

        change = patch.object(evidence, "calculate", full)
    elif name == "omit age in historical cutoff":
        # RS 00615.301 B.1.e uses age now. RS 00615.005 C uses the date of first entitlement,
        # which the engine lacks and bounds by birth year plus the earliest possible age.
        with (
            patch.object(gross, "_dwb_under_60", return_value=False),
            substitution(gross, "_refuse_historical_auxiliary", "year + first_age", "year"),
        ):
            yield
        return
    elif name == "adapter wage index plus one cent":
        y = wage.eligibility(person) - 2
        params = replace(PARAMS, nawi={**PARAMS.nawi, y: PARAMS.nawi[y] + 0.01})
        change = patch.dict(adapter.calculate.__kwdefaults__, params=params)
    elif name == "truncate indexed years before ranking":
        change = substitution(
            statutory_aime,
            "aime_with_computation_years",
            "sorted(indexed.values()",
            "sorted([int(v * 100) / 100 for v in indexed.values()]",
        )
    elif name == "omit first quarter in credit search":
        status = coverage.insured_status

        def omit(worker, years, when, **kwargs):
            if when.month <= 3 and when < person.claim:
                years = {**years, when.year: adapter.coverage_year(when.year, 0)}
            return status(worker, years, when, **kwargs)

        change = patch.object(coverage, "insured_status", omit)
    elif name == "allow 1979 transitional wages":
        # TransGuar.cpp:79 takes only a record that starts before 1979.
        change = substitution(
            wage, "guarantee", "min(p.earnings) >= 1979", "min(p.earnings) > 1979"
        )
    elif name == "lose one minimum year":
        change = substitution(wage, "minimum", "covered - 10", "covered - 11")
    elif name.startswith("earlier payment in "):

        def earlier(p, family, **kwargs):
            amounts = adapter.calculate(p, family, **kwargs)
            if name == f"earlier payment in {family}" and p.benefit == p.claim < person.benefit:
                key = "0.paid" if p.death else "worker"
                amounts[key] = adapter.dollars(Fraction(amounts[key]) + 1)
            return amounts

        change = patch.object(evidence, "calculate", earlier)
    elif name == "drop claim-year earnings":

        def drop(p):
            if p.benefit == p.claim:
                p = replace(p, earnings={y: a for y, a in p.earnings.items() if y != p.claim.year})
            return adapter.ssa_case(p)

        change = patch.object(evidence, "ssa_case", drop)
    elif name == "truncate record PIA":
        state = gross.record_state

        def truncate(*args, **kwargs):
            record = state(*args, **kwargs)
            return replace(record, pia=Fraction(int(record.pia)))

        change = patch.object(gross, "record_state", truncate)
    elif name == "retain L for widow-only minimum":
        winner = wage.winner

        def stale(p, *args):
            method, *values = winner(p, *args)
            if method == "C" and all("widow" in m.relationship for m in p.relatives):
                method = "L"
            return method, *values

        change = patch.object(wage, "winner", stale)
    elif name == "claim as payment month":
        benefits_for = gross.family_benefits

        def at_claim(*args, **kwargs):
            return benefits_for(*args, **dict(kwargs, payment_month=adapter.month(person.claim)))

        change = patch.object(gross, "family_benefits", at_claim)
    elif name in ("truncate exact worker payment", "truncate exact auxiliary payment"):
        worker = name == "truncate exact worker payment"
        field = "_own_monthly_benefit_validated" if worker else "_reduce_and_offset"
        amounts_for = getattr(gross, field)

        def down(*args, **kwargs):
            first, last = amounts_for(*args, **kwargs)
            return first if worker else Fraction(int(first)), Fraction(int(last))

        change = patch.object(gross, field, down)
    elif name == "trim earnings in place":
        insurance = wage.insurance

        def trim(person):
            for y in list(person.earnings):
                if y > person.claim.year:
                    del person.earnings[y]
            return insurance(person)

        change = patch.object(wage, "insurance", trim)
    elif name == "future wages each January":
        prefix = recompute._history_prefix
        change = patch.object(recompute, "_history_prefix", lambda h, b, y: prefix(h, b, max(h)))
    elif name == "cap annual credits at three":
        count = coverage._post1977_qc_count
        change = patch.object(
            coverage, "_post1977_qc_count", lambda *a, **kw: min(3, count(*a, **kw))
        )
    elif name == "wrong 1990 coverage threshold":
        change = patch.dict(wage.QC, {1990: 540})
    elif name == "keep nonpayable claimants":
        change = patch.object(evidence, "payable", lambda p: p)
    elif name == "withhold reindexing above a special minimum":
        # The law's rule in place of the program's (ReindWid.cpp:76–90).
        change = substitution(
            wage,
            "award",
            "not in without and before",
            'not in without and before and method != "C"',
        )
    elif name == "halve taxable bases":
        bases = {y: v / 2 for y, v in PARAMS.wage_base.items()}
        change = patch.dict(
            adapter.calculate.__kwdefaults__, params=replace(PARAMS, wage_base=bases)
        )
    elif name in ("zero 1990 COLA", "zero 1983 COLA"):
        change = patch.dict(COLAS, {int(name.split()[1]): 0})
    elif name == "default 1999 at 3.5%":
        change = patch.dict(
            adapter.calculate.__kwdefaults__, history_colas={**COLAS, 1999: Fraction("3.5")}
        )
    elif name == "shared 1999 at 1.5%":
        change = patch.dict(COLAS, {1999: Fraction("1.5")})
    elif name == "flat 8% credits":
        change = patch.object(type(PARAMS), "delayed_credit_annual_rate", lambda self, y: 0.08)
    elif name == "credits through survivor claim":
        months = adapter.credit_months
        change = patch.object(adapter, "credit_months", lambda p: months(replace(p, death=None)))
    elif name == "widow onset one year early":
        change = patch.object(evidence, "ssa_case", early_onset)
    elif name == "currently insured treated as fully insured":
        change = patch.object(evidence, "insurance_status", combined)
    elif name == "move last earnings year in place":
        change = patch.object(evidence, "ssa_case", move_last)
    elif name in (
        "never accept a yearly increase",
        "truncate recomputation base",
        "accept every positive gain",
    ):
        annual = recompute._annual_recomputation_validated
        change = patch.object(
            recompute,
            "_annual_recomputation_validated",
            lambda *a, **kw: damage(annual, name, *a, **kw),
        )
    elif any(kind == "parsed" and fault == name for kind, fault, _ in FAULTS):
        run = run_cases.run_case
        change = patch.object(
            run_cases, "run_case", lambda *a, **kw: parsed_fault(name, run(*a, **kw))
        )
    else:
        module, attribute, alter = {
            "AIME plus one": (statutory_aime, "aime", lambda value: value + 1),
            "PIA minus a dime": (benefits, "pia", lambda value: round(value - 0.1, 1)),
            "round paid dollars up": (gross, "_whole_dollars_validated", ceil),
            "recomputation formula plus $1": (recompute, "_exact_pia_validated", lambda v: v + 1),
            "one fewer early month": (adapter, "reduction", lambda n: max(0, n - 1)),
            "omit delayed credits": (adapter, "credit_months", lambda _: 0),
            "no widow reduction": (adapter, "beneficiary", no_widow_reduction),
            "omit credits for disabled widows": (
                adapter,
                "beneficiary",
                no_disabled_widow_credits,
            ),
        }[name]
        original = getattr(module, attribute)

        def changed(*args, **kwargs):
            if attribute == "_whole_dollars_validated":
                return alter(args[0])
            return alter(original(*args, **kwargs))

        change = patch.object(module, attribute, changed)
    with change:
        yield


def mutated(person, family, name):
    with planted(name, person):
        return adapter.calculate(person, family)


def replay(person, row, kind, name, directory):
    """Return "unseen", "open" (caught) or the cause that explained the fault away."""
    with planted(name, person):
        rid = run_cases.start_run(directory)
        changed = explain(person, evidence.run(person, row["family"], directory, rid))
    # The healthy result serves only to identify whether the mutation had an effect.
    keys = (
        "ours",
        "ssa",
        "raw_output",
        "bucket",
        "cause",
        "exact",
        "annual_ours",
        "annual_ssa",
        "checks",
        "quarters",
        "quarters_at_benefit",
    )
    if (
        name in ("retain L for widow-only minimum", "withhold reindexing above a special minimum")
        and row["detail"]["method"] == "C"
    ):
        return changed.get("cause", changed["bucket"])
    if all(
        json.loads(json.dumps(after.get(k))) == json.loads(json.dumps(before.get(k)))
        for before, after in [
            (row, changed),
            (row.get("full_family", {}), changed.get("full_family", {})),
        ]
        for k in keys
    ):
        return "unseen"
    return changed.get("cause", changed["bucket"])


def experiment(path, limit):
    marker = run_cases.current_run_id(path.parent)
    data = run_cases.require_run(json.loads(path.read_text()), marker)
    summary = json.loads((path.parent / "summary.json").read_text())
    run_cases.require_run(summary, marker)
    assert data["revisions"] == fetch(verify=True)
    assert summary == {k: v for k, v in data.items() if k != "cases"}
    samples = {}
    current = []
    special = []
    threshold = []
    searches = []
    minima = []
    groups = defaultdict(list)
    earlier = defaultdict(list)
    for family in data["families"]:
        rows = [r for r in data["cases"] if r["family"] == family]
        people = generate(family, data["count"], data["seed"])
        controls = []
        for person, row in zip(people, rows, strict=True):
            run_cases.require_run(row, marker)
            if row["bucket"] in ("agreed", "disagreed"):
                if family == "retired":
                    start = fra(person.birth)
                    if (
                        start.month <= 3
                        and start.year < person.claim.year
                        and person.earnings.get(start.year, 0) >= wage.QC[start.year]
                    ):
                        searches.append((person, row))
                    if 10 < row["detail"]["coverage_years"] <= 30 and "C" not in row["methods"]:
                        minima.append((person, row))
                if person.claim < person.benefit:
                    earlier[family].append((person, row))
                amount = person.earnings.get(1990, 0)
                if min(4, amount // wage.QC[1990]) != min(4, amount // 540):
                    threshold.append((person, row))
            if set(row["methods"]) >= {"C", "W"}:
                special.append((person, row))
            if "payable_indices" in row:
                current.append((person, row))
            if row["bucket"] == "disagreed":
                groups[row["cause"]].append((person, row))
            if row["bucket"] == "agreed" or (
                family == "insured" and row["bucket"] == "not_insured" and row["ssa"] == row["ours"]
            ):
                assert row["ssa"] == row["ours"]
                controls.append((person, row))
        samples[family] = Random(0).sample(controls, min(limit, len(controls)))
    explained = [
        item for rows in groups.values() for item in Random(0).sample(rows, min(limit, len(rows)))
    ]
    for sample in [*samples.values(), explained]:
        for person, row in sample:
            family = row["family"]
            assert json.loads(json.dumps(person.facts(), default=str)) == row["person"]
            if row.get("payable_indices"):
                person = evidence.payable(person)
            result = cases.parse_output(row["raw_output"])
            assert not cases.check_beneficiaries(
                result, cases.expected_beneficiaries(adapter.ssa_case(person))
            )
            assert row["ssa"] == {
                "insured": result["insured_status"]["combined"],
                **printed(result, family),
            }
            amounts = evidence.calculate_path(person, family, row["ours"]["insured"])
            assert amounts.pop("exact", None) == row.get("exact")
            assert amounts.pop("annual", None) == row.get("annual_ours")
            assert row["ours"] == {"insured": adapter.insurance(person), **amounts}
    report = []
    with TemporaryDirectory(dir=path.parent) as folder:
        for kind, name, family in FAULTS:
            if name.startswith("earlier payment in ") or name == "claim as payment month":
                sample = earlier[family][:limit]
            elif name == "retain L for widow-only minimum":
                sample = []
                for person, row in special[:limit]:
                    widows = tuple(m for m in person.relatives if "widow" in m.relationship)
                    p = replace(person, relatives=widows)
                    baseline = explain(p, evidence.run(p, family, Path(folder), marker))
                    if baseline.get("detail", {}).get("method") == "C":
                        sample.append((p, dict(baseline, id=row["id"] + "-widows")))
            elif name == "currently insured treated as fully insured":
                sample = current[:limit]
            elif name in (
                "keep nonpayable claimants",
                "full household payment plus $1",
                "omit age in historical cutoff",
            ):
                sample = [
                    item
                    for item in current
                    if item[1]["payable_indices"]
                    and (
                        name == "keep nonpayable claimants"
                        or item[1]["bucket"] in ("agreed", "disagreed")
                    )
                ][:limit]
            elif name == "omit first quarter in credit search":
                sample = searches[:limit]
            elif name == "lose one minimum year":
                sample = minima[:limit]
            elif name in (
                *CROSSINGS,
                EARLY_COLA,
                LATE_COLA,
                LATE_START,
                "allow 1979 transitional wages",
            ):
                if name != "allow 1979 transitional wages":
                    months = {
                        **dict.fromkeys(CROSSINGS, date(2000, 1, 1)),
                        LATE_START: date(1999, 12, 1),
                    }
                    wages = {**dict.fromkeys(range(1989, 1998), 4000), 1999: 420}
                    p = Person(
                        date(1937, 1, 2),
                        "male",
                        {**wages, 1998: CROSSINGS.get(name, 8500)},
                        date(1999, 1, 1),
                        months.get(name, date(2001, 7, 1)),
                    )
                else:
                    day = date(1987, 12, 1)
                    p = Person(
                        date(1922, 1, 1),
                        "female",
                        dict(enumerate([200000, 1160, 1241, 1360, 1480, 1560, 1640, 1760], 1979)),
                        day,
                        day,
                    )
                baseline = explain(p, evidence.run(p, family, Path(folder), marker))
                sample = [(p, dict(baseline, id=name))]
            elif name == "wrong 1990 coverage threshold":
                sample = threshold[:limit]
            elif name == "withhold reindexing above a special minimum":
                sample = special[:limit]
            else:
                sample = samples.get(family, []) + explained
            if not sample:
                continue
            outcomes = {
                row["id"]: replay(person, row, kind, name, Path(folder)) for person, row in sample
            }
            caught = [i for i, o in outcomes.items() if o == "open"]
            escaped = {i: o for i, o in outcomes.items() if o not in ("open", "unseen", "agreed")}
            agreed = [i for i, o in outcomes.items() if o == "agreed"]
            changed = len(agreed) + len(caught) + len(escaped)
            print(name, changed, len(caught), len(escaped), len(agreed), flush=True)
            report.append(
                {
                    "kind": kind,
                    "fault": name,
                    "family": family,
                    "changed": changed,
                    "became_agreed": agreed,
                    "caught": caught,
                    "explained_away": escaped,
                    "tested": len(sample),
                    "controls": [row["id"] for _, row in sample],
                }
            )
    write(path.parent / "faults.json", {"run_id": marker, "experiments": report}, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--limit", type=int, default=60)
    arguments = parser.parse_args()
    experiment(arguments.results, arguments.limit)
