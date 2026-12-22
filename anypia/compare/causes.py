"""One change per switch. Keep the original two answers and all failed trials."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from fractions import Fraction
from itertools import combinations

import wage
from evidence import CALCULATION_ERRORS, calculate_path, displayed, rebuild
from people import cohort, fra, shift
from pinned import QC_AMOUNTS, gross
from shrink import differences


@dataclass(frozen=True)
class Switch:
    kind: str
    sentence: str
    citation: str
    source: str
    method: str = ""


CORRECTIONS = {
    "original_cola": {"undo_correction": True},
    "no_inheritance": {"inherit": False},
    "small_increase": {"accept_small": True},
}


SWITCHES = {
    "original_cola": Switch(
        "parameter",
        "SSA uses 2.4% for December 1999 before July 2001, our history has 2.5%.",
        "poms_rs_00601_122.html “All payments made before 7/01 were based on the 2.4% "
        "increase and are considered to be correct.”",
        "piaparms.h:537-539, piaparms.cpp:99,1383-1386 and ret_history.json 1999",
    ),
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
        "WageInd.cpp:79-102, recompute.py:580-600",
    ),
    "special_minimum": Switch(
        "scope",
        "SSA selected the special minimum instead of the ordinary wage-indexed formula.",
        "42 U.S.C. 415(a)(1)(C)(i)",
        "Pifc.cpp:24-75, SpecMin.cpp:116-144",
        "C",
    ),
    "transitional": Switch(
        "scope",
        "SSA selected the transitional guarantee for the worker.",
        "42 U.S.C. 415(a)(4)(B)(i)",
        "Pifc.cpp:24-75, TransGuar.cpp:113-121",
        "N",
    ),
    "reindexed": Switch(
        "scope",
        "SSA used a higher reindexed widow(er) benefit on a survivor row.",
        "42 U.S.C. 402(e)(2)(B) and poms_rs_00615_302.html",
        "piacal.cpp:205-215",
        "W",
    ),
}


def verify_award(person, aime, methods, amounts, detail, ordinary):
    # The transitional guarantee supplies only the PIA and family maximum.
    pair = (amounts["pia"], amounts["maximum"]) if "N" in methods else None
    result = wage.award(person, aime, pair)
    # Act §215(a)(4)(B) requires credited wages, not just a record starting
    # before 1979. TransGuar.cpp:74–79 tests the record's starting year.
    birthday = person.birth - timedelta(days=1)
    before62 = person.death and (person.death.year, person.death.month, person.death.day) < (
        birthday.year + 62,
        birthday.month,
        birthday.day,
    )
    if "N" in methods:
        if sum(a for y, a in person.earnings.items() if y <= 1978) <= 0:
            raise ValueError("Transitional guarantee requires positive pre-1979 wages")
        if person.onset or not 1917 <= birthday.year <= 1921 or before62:
            raise ValueError("Transitional guarantee age or benefit type")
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
        if detail["method"] not in {"L", "O", "S"}:
            raise ValueError("RS 00615.302 B.1 requires a 1977 amendment death PIA")
        for i, code in enumerate(methods):
            if code != "W":
                continue
            m = person.relatives[i]
            first = m.start.year if m.onset else cohort(m.birth) + 60
            if (
                not before62
                or "widow" not in m.relationship
                or max(first, person.death.year) < 1985
                or Fraction(amounts[f"{i}.full"]) <= Fraction(amounts["pia"])
            ):
                raise ValueError("RS 00615.302 reindexed widow eligibility")
    if detail["method"] in ("N", "C") and Fraction(amounts["pia"]) <= Fraction(ordinary["pia"]):
        raise ValueError(f"Alternative PIA does not beat wage PIA at {person.benefit}")
    if not result:
        raise ValueError(f"Transitional eligibility, PIA or family maximum at {person.benefit}")
    method, codes, expected = result
    if method != detail["method"] or codes != methods:
        raise ValueError(f"SSA method at {person.benefit}")
    actual = amounts | {k: v for k, v in detail.items() if k != "method"}
    if expected != actual:
        fields = [k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k)]
        if "pias" in fields:
            fields += [k for k, v in expected["pias"].items() if actual["pias"].get(k) != v]
        raise ValueError(f"SSA award at {person.benefit} differs in {sorted(fields)}")
    return (set(codes) | {method}) - {"L"}


def verified_methods(person, row, ordinary=None):
    ordinary = ordinary or rebuild(person, row)
    amounts = row["ssa"]
    aime = row["checks"]["observed_or_inferred"]["aime"]
    if row["family"] == "recompute":
        pia = row["retirement"]["pia"]
        if amounts != {"insured": amounts["insured"], "pia": pia, "recomputed": pia}:
            raise ValueError("Inconsistent final PIA")
        amounts = {"insured": amounts["insured"], **row["retirement"]}
    methods = verify_award(person, aime, row["methods"], amounts, row["detail"], ordinary)
    dates = [person.claim, *(date(y, 1, 1) for y in wage.januaries(person))]
    for day, (year, average), award, base in zip(
        dates, row["annual_aimes"], row["annual_ssa"], ordinary["annual"], strict=True
    ):
        if (
            year != day.year
            or award["date"] != day.isoformat()
            or average != award["checks"]["observed_or_inferred"]["aime"]
            or award["checks"]["mismatches"]
        ):
            raise ValueError("Missing or inconsistent annual award")
        methods.update(
            verify_award(
                replace(person, benefit=day),
                average,
                award["methods"],
                award["amounts"],
                award["detail"],
                base,
            )
        )
    return methods


def trial(person, row, changes, ordinary, methods, ours):
    kwargs = {}
    for change in changes:
        kwargs.update(CORRECTIONS.get(change, {}))
    if kwargs:
        try:
            insured = ours["insured"]
            ours = dict(calculate_path(person, row["family"], insured, **kwargs), insured=insured)
        except gross.FamilyConfigurationUnsupported:
            return None, None
    remaining = methods - {SWITCHES[c].method for c in changes}
    ssa = row["ssa"] if remaining else displayed(ordinary)
    return {"ssa": ssa, "ours": displayed(ours)}, ours


def explain(person, row):
    try:
        full = None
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
    # RS 00601.122. Only observations before the correction can be affected.
    if "original_cola" in options:
        when = [person.benefit, *(date.fromisoformat(a["date"]) for a in row["annual_ssa"])]
        event = person.death or person.onset
        first = min(cohort(person.birth) + 62, event.year if event else person.claim.year)
        if first >= 2000 or not any(date(1999, 12, 1) <= day < date(2001, 7, 1) for day in when):
            raise ValueError("December 1999 COLA outside historical window")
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
        # RS 00605.501A. Each subset carries its own balance into January.
        # Scope switches affect SSA's award but leave the wage path unchanged.
        rules = [name for name in options if name in CORRECTIONS]
        paths = [ordinary["annual"]]
        for size in range(1, len(rules) + 1):
            for subset in combinations(rules, size):
                paths.append(rebuild(person, row, subset)["annual"])
        crossed = {}
        for engine, *others in zip(ours["annual"][1:], *(p[1:] for p in paths), strict=True):
            gain = engine["increase"]
            for other in others:
                if (Fraction(gain) >= 1) != (Fraction(other["increase"]) >= 1):
                    crossed[str(engine["year"])] = [gain, other["increase"]]
                    break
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
    methods = verified_methods(person, row, ordinary)
    row["ssa_verified"] = True
    ours = dict(row["ours"], annual=row["annual_ours"])
    if row["family"] != "recompute":
        ours["exact"] = row["exact"]
    # RS 00605.501A and RS 00601.122 interact. Check the complete path even
    # if the two programs eventually converge on the same amount.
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
    for change, spec in SWITCHES.items():
        if spec.method:
            if spec.method in methods:
                options.append(change)
        else:
            changed = rebuild(person, row, [change])
            if changed is None:
                raise ValueError(f"Missing {change} reconstruction")
            if changed != ordinary:
                options.append(change)
    if not methods and ours == ordinary:
        if not options and row["ours"] == row["ssa"]:
            row["bucket"] = "agreed"
            del row["trials"]
            return
        raise ValueError("Unreconciled ordinary award")

    verify_rules(person, row, ours, ordinary, options)
    for size in range(1, len(options) + 1):
        for changes in combinations(options, size):
            name = "+".join(changes)
            test, corrected = trial(person, row, changes, ordinary, methods, ours)
            row["trials"][name] = test
            row.setdefault("annual_trials", {})[name] = corrected and corrected["annual"]
            if corrected != rebuild(person, row, rules.difference(changes)):
                raise ValueError(f"Engine trial differs from rebuild for {name}")
            if (
                test
                and not row["checks"]["mismatches"]
                and methods <= {SWITCHES[c].method for c in changes}
                and corrected == ordinary
                and rebuild(person, row, changes) == ours
            ):
                row.update(bucket="disagreed", cause=name)
                if size > 1:
                    row["why_pair"] = " ".join(SWITCHES[c].sentence for c in changes)
                return

    if not row["checks"]["mismatches"]:
        raise ValueError("No rule set reconciles both award histories")
