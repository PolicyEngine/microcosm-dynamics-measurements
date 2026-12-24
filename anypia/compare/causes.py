"""One change per switch. Keep the original two answers and all failed trials."""

from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction
from itertools import combinations

import checks
import wage
from adapter import ssa_case
from evidence import CALCULATION_ERRORS, calculate_path, dates, displayed, rebuild, stated
from people import cohort, fra, shift
from pinned import QC_AMOUNTS, cases, gross
from shrink import differences


@dataclass(frozen=True)
class Switch:
    kind: str
    sentence: str
    citation: str
    source: str
    method: str = ""
    # What to say when another method paid more, so that SSA never selected this one.
    hidden: str = ""


CORRECTIONS = {
    "no_inheritance": {"inherit": False},
    "small_increase": {"accept_small": True},
}


# What SSA's detail page prints beside the amounts it pays.
PRINTED = ("worker_exact", "dividends", "pias", "coverage_years")

SWITCHES = {
    "no_inheritance": Switch(
        "engine",
        "The batch survivor calculation omits the deceased worker’s delayed credits.",
        "ssa_act_202_215_excerpts.txt 202(e)(2)(C) “would upon application have received” "
        "and poms_rs_00615_710.html “Include the DRCs.”",
        "piacal.cpp:190-215",
    ),
    "small_increase": Switch(
        "engine",
        "SSA calculates afresh while the annual fold declines increases below $1.",
        "poms_rs_00605_501.html “The increase in the PIA after the recomputation must equal "
        "at least $1.00.”",
        "WageInd.cpp:79-102, recompute.py:590-608",
    ),
    "special_minimum": Switch(
        "scope",
        "SSA selected the special minimum instead of the ordinary wage-indexed formula.",
        "42 U.S.C. 415(a)(1)(C)(i)",
        "Pifc.cpp:24-75, SpecMin.cpp:116-144",
        "C",
        "Without that, SSA would have selected the special minimum.",
    ),
    "transitional": Switch(
        "scope",
        "SSA selected the transitional guarantee for the worker.",
        "42 U.S.C. 415(a)(4)(B)(i)",
        "Pifc.cpp:24-75, TransGuar.cpp:113-121",
        "N",
        "Without that, SSA would have selected the transitional guarantee.",
    ),
    "reindexed": Switch(
        "scope",
        "SSA used a higher reindexed widow(er) benefit on a survivor row.",
        "42 U.S.C. 402(e)(2)(B) and poms_rs_00615_302.html",
        "piacal.cpp:205-215",
        "W",
        "Without that, SSA would have used a higher reindexed widow(er) benefit.",
    ),
}


def join(first, second):
    """Put two records of one award together. A value that both state has to be the same."""
    both = first | second
    for key in first.keys() & second.keys():
        if isinstance(first[key], dict):
            both[key] = join(first[key], second[key])
        elif first[key] != second[key]:
            raise ValueError(f"Two saved copies of {key} differ")
    return both


def lawful(person, methods, amounts, detail):
    """Refuse an award that the law doesn't allow. wage.award follows the program instead."""
    # Act §215(a)(4)(B). TransGuar.cpp:74–79 tests when the record starts, not its wages.
    if "N" in methods and sum(a for y, a in person.earnings.items() if y <= 1978) <= 0:
        raise ValueError("Transitional guarantee requires positive pre-1979 wages")
    if "C" in methods:
        # §215(a)(1)(C). Count years reaching a quarter of the old base
        # through 1990 and 15 percent thereafter.
        last = person.death.year if person.death else person.benefit.year - 1
        covered = sum(
            a >= wage.OLD_BASE[y] * (Fraction(1, 4) if y <= 1990 else Fraction(3, 20))
            for y, a in person.earnings.items()
            if y <= last
        )
        if person.benefit.year < 1973 or covered <= 10 or covered != detail["coverage_years"]:
            raise ValueError("Special minimum requires over ten years of coverage")
    if "W" in methods:
        # ReindWid.cpp:76–90 doesn't test the method of the death PIA.
        if detail["method"] not in {"L", "O", "S"}:
            raise ValueError("RS 00615.302 B.1 requires a 1977 amendment death PIA")
        birthday = person.birth - timedelta(days=1)
        before62 = person.death and (person.death.year, person.death.month, person.death.day) < (
            birthday.year + 62,
            birthday.month,
            birthday.day,
        )
        for i, code in enumerate(methods):
            if code != "W":
                continue
            m = person.relatives[i]
            # RS 00615.302 B.1 and D.1. The first year in which she's 60, or is at least 50 and
            # disabled. ReindWid.cpp:87–88 takes the year in which a disabled widow claims.
            first = cohort(m.birth) + 60
            if m.onset:
                first = min(first, max(first - 10, m.onset.year))
            if (
                not before62
                or "widow" not in m.relationship
                or max(first, person.death.year) < 1985
                or Fraction(amounts[f"{i}.full"]) <= Fraction(amounts["pia"])
            ):
                raise ValueError("RS 00615.302 reindexed widow eligibility")


def verify_award(person, aime, award):
    methods, detail = award["methods"], award["detail"]
    lawful(person, methods, award["amounts"], detail)
    method, codes, expected = wage.award(person, aime)
    if method != detail["method"] or codes != methods:
        raise ValueError(f"SSA method at {person.benefit}")
    actual = join(award["amounts"], detail)
    del actual["method"]
    if expected != actual:
        fields = [k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k)]
        if "pias" in fields:
            fields += [k for k, v in expected["pias"].items() if actual["pias"].get(k) != v]
        raise ValueError(f"SSA award at {person.benefit} differs in {sorted(fields)}")
    # SSA's own lines state the award once more. Each person has one line, in the order of the
    # input, and the lines name every amount that the award has to hold beside its detail.
    lines = cases.parse_output(award["raw_output"])
    printed = stated(lines)
    join(award, printed)
    if (
        cases.check_beneficiaries(lines, cases.expected_beneficiaries(ssa_case(person)))
        or award["amounts"].keys() != printed["amounts"].keys()
    ):
        raise ValueError(f"SSA's lines at {person.benefit} don't state this family's award")
    return selected(method, codes)


def selected(method, codes):
    """Name the methods that set an amount, apart from the ordinary wage-indexed one."""
    return (set(codes) | {method}) - {"L", " "}


def verified_methods(person, row):
    amounts = join(row["ssa"], row.get("retirement", {}))
    named = set(amounts)
    if row["family"] == "recompute":
        named = {"insured", "pia", "recomputed"}
        if amounts.pop("recomputed") != amounts["pia"]:
            raise ValueError("Inconsistent final PIA")
    if row["ssa"].keys() != named:
        raise ValueError("SSA's final award lacks an amount under its own name")
    control = rebuild(person, row)
    if row["wage_only"] != (control and displayed(control)):
        raise ValueError("The saved wage-only control doesn't follow from the record")
    final = {**row, "date": person.benefit.isoformat(), "amounts": amounts}
    latest = person.benefit.year, row["checks"]["observed_or_inferred"]["aime"]
    if row["annual_ssa"][-1]["date"] == final["date"]:
        join(final, row["annual_ssa"][-1])
    methods = set()
    for day, (year, average), award in [
        (person.benefit, latest, final),
        *zip(dates(person), row["annual_aimes"], row["annual_ssa"], strict=True),
    ]:
        if (
            year != day.year
            or award["date"] != day.isoformat()
            or average != award["checks"]["observed_or_inferred"]["aime"]
            or award["checks"]["mismatches"]
        ):
            raise ValueError("Missing or inconsistent annual award")
        at = replace(person, benefit=day)
        checks.verify_audit(at, award["checks"])
        methods |= verify_award(at, average, award)
    return methods


def without(person, row, methods):
    """Work out SSA's award at every date with some of its methods switched off."""
    schedule = [*zip(dates(person), (a for _, a in row["annual_aimes"]), strict=True)]
    schedule.append((person.benefit, row["checks"]["observed_or_inferred"]["aime"]))
    remaining = set()
    path = []
    for day, aime in schedule:
        at = replace(person, benefit=day)
        method, codes, award = wage.award(at, aime, methods)
        remaining |= selected(method, codes)
        detail = {"method": method, **{k: award.pop(k) for k in PRINTED if k in award}}
        lawful(at, codes, award, detail)
        path.append({"date": day.isoformat(), "amounts": award, "detail": detail})
    final = path.pop()
    ssa = final["amounts"]
    if row["family"] == "recompute":
        ssa = {"insured": ssa["insured"], "pia": ssa["pia"], "recomputed": ssa["pia"]}
    return remaining, {"ssa": ssa, "detail": final["detail"], "annual_ssa": path}


def involved(person, row, methods):
    """Add the methods SSA would turn to once the ones it selected are switched off."""
    found, new = set(), methods
    while new:
        found |= new
        new = without(person, row, found)[0] - found
    return found


def trial(person, row, changes, ours):
    kwargs = {}
    for change in changes:
        kwargs.update(CORRECTIONS.get(change, {}))
    if kwargs:
        try:
            insured = ours["insured"]
            ours = dict(calculate_path(person, row["family"], insured, **kwargs), insured=insured)
        except gross.FamilyConfigurationUnsupported:
            return None, None, None
    _, ssa = without(person, row, {SWITCHES[c].method for c in changes})
    pair = {"family": row["family"], "ours": displayed(ours), "annual_ours": ours["annual"]}
    pair |= {"exact": ours.get("exact"), **ssa}
    return {"ssa": pair["ssa"], "ours": pair["ours"]}, ours, differences(pair)


def explain(person, row):
    try:
        full = None
        if "payable_indices" in row:
            # These repeat what the row for the whole household states.
            again = {k: v for k, v in row["nonpayable"].items() if k in ("ours", "ssa", "refusal")}
            again |= {k: row[k] for k in ("insurance", "quarters")}
            whole = row.get("full_family", row)
            if join(whole, again) != whole:
                raise ValueError("The nonpayable amounts aren't in the whole household's award")
        if row.get("payable_indices"):
            # The unfiltered run also returned amounts. Verify them separately
            # before judging the eligible members' shares on their own.
            full = row["full_family"]
            try:
                decide(person, full)
            except CALCULATION_ERRORS as exc:
                full["bucket"] = "open"
                full["checks"]["mismatches"]["proof"] = repr(exc)
            if full["bucket"] not in {"agreed", "disagreed"}:
                reason = full.get("refusal") or full["checks"]["mismatches"] or full["bucket"]
                raise ValueError(f"Unverified full-family calculation ({reason})")
            person_for_award = replace(
                person, relatives=tuple(person.relatives[i] for i in row["payable_indices"])
            )
        else:
            person_for_award = person
        category = row["bucket"]
        unpaid = category in ("currently_only_widow", "not_insured")
        if unpaid:
            row["bucket"] = "open"
        decide(person_for_award, row)
        if unpaid and row["bucket"] in ("agreed", "disagreed"):
            if row["bucket"] == "disagreed":
                row.setdefault("nonpayable", {}).update(
                    cause=row.pop("cause"), trials=row.pop("trials")
                )
                row.pop("why_pair", None)
            row["bucket"] = category
        if full:
            if row["bucket"] not in {"agreed", "disagreed"}:
                raise ValueError("Unverified payable household")
            if full["bucket"] == "disagreed":
                if row.get("cause") and not set(row["cause"].split("+")) <= set(
                    full["cause"].split("+")
                ):
                    raise ValueError("Incompatible household explanations")
                row.update(bucket="disagreed", cause=full["cause"], cause_household="full_family")
                if "why_pair" in full:
                    row["why_pair"] = full["why_pair"]
    except CALCULATION_ERRORS as exc:
        row["checks"].setdefault("mismatches", {})["proof"] = repr(exc)
        row["bucket"] = "open"
    finally:
        if person.fingerprint() != row.get("fingerprint"):
            row["checks"].setdefault("mismatches", {})["facts"] = True
            row["bucket"] = "open"
        if row["bucket"] != "disagreed":
            row.pop("cause", None)
            row.pop("cause_household", None)
            row.pop("why_pair", None)
        for item in (row, full):
            if item and item["bucket"] == "open" and not item.get("ssa_verified"):
                note = "SSA award verification incomplete. Some PIAs or dividends may be unchecked."
                if note not in item.get("limits", []):
                    item.setdefault("limits", []).append(note)
    return row


def verify_rules(person, row, ours, ordinary, options):
    if "no_inheritance" in options:
        # Act §202(w). At least one fully insured month after FRA and before death or 70.
        end = min(shift(person.death, 0), shift(person.birth - timedelta(days=1), 840))
        last = shift(end, -1)
        count = 0
        for y, amount in person.earnings.items():
            if y <= last.year:
                earned = amount // QC_AMOUNTS[y] if y >= 1978 else 4 * (amount >= 200)
                count += min(earned, 4 if y < last.year else (last.month + 2) // 3)
        needed = min(40, max(6, cohort(person.birth) + 62 - max(1951, cohort(person.birth) + 22)))
        if (
            last < fra(person.birth)
            or count < needed
            or not any("widow" in m.relationship for m in person.relatives)
        ):
            raise ValueError("No inheritable delayed credit")

    if row["family"] == "recompute":
        # RS 00605.501A. Only the $1 rule can change the balance carried into January.
        crossed = {
            str(engine["year"]): [engine["increase"], other["increase"]]
            for engine, other in zip(ours["annual"][1:], ordinary["annual"][1:], strict=True)
            if (Fraction(engine["increase"]) >= 1) != (Fraction(other["increase"]) >= 1)
        }
        if crossed:
            row["thresholds"] = crossed
            row["checks"]["mismatches"]["threshold"] = list(map(int, crossed))
            if "small_increase" not in options:
                options.append("small_increase")
    if (
        "small_increase" in options
        and not row["checks"]["mismatches"]
        and not any(
            person.earnings.get(a["year"] - 1)
            and 0 < Fraction(a["pia"]) - Fraction(a["previous"]) < 1
            for a in ours["annual"][1:]
        )
    ):
        raise ValueError("No earned January increase below $1")


def decide(person, row):
    if row["bucket"] not in ("open", "agreed", "disagreed"):
        if row.get("status") == "ran":
            verified_methods(person, row)
        return
    row.update(bucket="open", trials={})
    for key in ("cause", "why_pair", "annual_trials"):
        row.pop(key, None)
    row.pop("ssa_verified", None)
    if row["checks"].get("mismatches"):
        return
    if "refusal" in row:
        raise ValueError(f"Engine refusal ({row['refusal']})")
    ordinary = rebuild(person, row)
    if not ordinary:
        raise ValueError("Missing or inconsistent AIME history")
    methods = verified_methods(person, row)
    row["ssa_verified"] = True
    ours = dict(row["ours"], annual=row["annual_ours"])
    if row["family"] != "recompute":
        ours["exact"] = row["exact"]
    # Check the complete path even if the two programs eventually converge.
    rules = set(CORRECTIONS)
    if rebuild(person, row, rules, engine=True) != ours:
        raise ValueError("Engine amounts or annual decisions differ from the rebuild")
    if any(
        a["checks"]["expected"]["aime"] != a["checks"]["observed_or_inferred"]["aime"]
        for a in [row, *row["annual_ssa"]]
    ):
        if not ours["insured"] and not row["ssa"]["insured"] and not differences(row):
            row["bucket"] = "not_insured"
            return
        raise ValueError("Different wage-indexed AIMEs")
    options = []
    needed = involved(person, row, methods)
    for change, spec in SWITCHES.items():
        if spec.method:
            if spec.method in needed:
                options.append(change)
        else:
            changed = rebuild(person, row, [change])
            if changed is None:
                raise ValueError(f"Missing {change} reconstruction")
            if changed != ordinary:
                options.append(change)
    if not methods and ours == ordinary:
        if not options and not differences(row):
            row["bucket"] = "agreed"
            del row["trials"]
            return
        raise ValueError("Unreconciled ordinary award")

    verify_rules(person, row, ours, ordinary, options)
    for size in range(1, len(options) + 1):
        for changes in combinations(options, size):
            name = "+".join(changes)
            test, corrected, unequal = trial(person, row, changes, ours)
            row["trials"][name] = test
            row.setdefault("annual_trials", {})[name] = corrected and corrected["annual"]
            if corrected != rebuild(person, row, rules.difference(changes)):
                raise ValueError(f"Engine trial differs from rebuild for {name}")
            if (
                test
                and not row["checks"]["mismatches"]
                and not unequal
                and corrected == ordinary
                and rebuild(person, row, changes) == ours
            ):
                row.update(bucket="disagreed", cause=name)
                if size > 1:
                    specs = [SWITCHES[c] for c in changes]
                    hidden = [s for s in specs if s.method and s.method not in methods]
                    sentences = [s.sentence for s in specs if s not in hidden]
                    row["why_pair"] = " ".join([*sentences, *(s.hidden for s in hidden)])
                return

    if not row["checks"]["mismatches"]:
        raise ValueError("No rule set reconciles both award histories")
