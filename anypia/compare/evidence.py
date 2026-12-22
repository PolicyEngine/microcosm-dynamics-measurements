"""Collect the same evidence from SSA for every answer to a given claim."""

from dataclasses import replace
from datetime import date

import wage
from adapter import calculate, insurance_status, ssa_case
from checks import award_detail, check, detail_values, input_matches
from engine import check_rankings, rankings
from pinned import BINARY, cases, gross, run_cases

CALCULATION_ERRORS = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    LookupError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def printed(result, family):
    amounts = {"pia": result["primary_insurance_amount"]}
    if family == "recompute":
        return dict(amounts, recomputed=amounts["pia"])
    amounts["maximum"] = result["maximum_family_benefit"]
    index = 0
    for row in result["benefits"]:
        if row["role"] == "worker":
            amounts["worker"] = row["benefit"]
        else:
            amounts[f"{index}.full"] = row["full_benefit"]
            amounts[f"{index}.paid"] = row["benefit"]
            index += 1
    return amounts


def observe(person, directory, rid):
    """Check the file even when the calculator cannot produce an answer."""
    try:
        result = run_cases.run_case(ssa_case(person), BINARY, directory, run_id=rid)
        run_cases.require_run(result, rid)
        valid = input_matches(person, artifact(directory / "case.pia", rid))
        if result["status"] == "ran":
            raw = cases.parse_output(result["raw_output"])
            valid &= all(raw[k] == result[k] for k in raw if k != "messages")
        return result, valid
    except CALCULATION_ERRORS as exc:
        return {"status": "invalid", "raw_output": "", "messages": [repr(exc)]}, False


def artifact(path, rid):
    try:
        return run_cases.read_artifact(path, rid)
    except OSError:
        return ""


def payable(person):
    # Act §202(d)–(h), RS 00301.101B. Children and surviving caregivers qualify
    # on current insurance. Widows and the worker's parents require full insurance.
    members = tuple(m for m in person.relatives if m.relationship in ("child", "parent_in_care"))
    return replace(person, relatives=members)


def run(person, family, directory, run_id):
    fingerprint = person.fingerprint()
    row = collect(person, family, directory, run_id)
    flags = row["insurance"]
    if flags.get("currently") and flags.get("fully") is False:
        indices = [
            i
            for i, m in enumerate(person.relatives)
            if m.relationship not in ("widow", "disabled_widow", "divorced_widow", "parent")
        ]
        if len(indices) != len(person.relatives):
            original = row
            if indices:
                reduced = payable(person)
                row = collect(reduced, family, directory / "payable", run_id)
                row["full_family"] = original
                if (
                    reduced
                    != replace(person, relatives=tuple(person.relatives[i] for i in indices))
                    or original["checks"]["mismatches"]
                    or original["status"] != "ran"
                    or row["insurance"] != flags
                ):
                    row["checks"]["mismatches"]["family"] = True
                    row["bucket"] = "open"
            elif row["status"] == "ran" and not row["checks"]["mismatches"]:
                # cases.py requires a nonempty family for a survivor calculation.
                row["bucket"] = "currently_only_widow"
            row["limits"].append("Only currently insured. Widows excluded from payable shares.")
            row["payable_indices"] = indices
            excluded = {
                f"{i}.{k}"
                for i in range(len(person.relatives))
                if i not in indices
                for k in ("full", "paid")
            }
            row["nonpayable"] = {
                side: {k: v for k, v in original[side].items() if k in excluded}
                for side in ("ours", "ssa")
            }
            if "refusal" in original:
                row["nonpayable"]["refusal"] = original["refusal"]
    row["fingerprint"] = fingerprint
    return row


def collect(person, family, directory, run_id):
    row = {
        "run_id": run_id,
        "family": family,
        "kind": person.kind,
        "insurance": {},
        "ours": {},
        "ssa": {},
        "methods": [],
        "bucket": "open",
        "wage_only": None,
    }
    errors = {}
    observed = {}
    row["limits"] = [
        "SSA reports only the combined insured flag. SSA quarter counts are unchecked."
    ]
    if person.relatives:
        row["limits"].append("SSA does not print pre-dollar auxiliary payments.")
    row["limits"].append(
        "The implied indexing year is a separate diagnostic from SSA's printed wages."
    )
    if not person.death:
        row["limits"].append(
            "Worker age, reduction and credit months inferred from SSA are checked by separate diagnostics."
        )
    if family == "recompute":
        row["limits"].append(
            "Our recomputation returns no worker payment or family maximum. SSA's amounts are checked against the rebuild only."
        )
    # anypiabdoc.cpp:258–269 prints only a combined flag, never SSA's annual QCs.
    try:
        rebuilt, counts = wage.insurance(person)
        row.update(insurance=rebuilt, quarters=counts)
    except CALCULATION_ERRORS as exc:
        errors["rebuild"] = repr(exc)
    ours = row["ours"]
    try:
        flags, actual = insurance_status(person)
        ours["insured"] = any(flags.values())
        if flags != row["insurance"]:
            errors["insurance"] = flags
        if actual != row.get("quarters"):
            errors["quarters"] = actual
        if family == "recompute":
            # Compare the entire earnings record as well as QCs available at claim.
            later = replace(person, claim=person.benefit)
            expected, earned = wage.insurance(later)
            actual_flags, reported = insurance_status(later)
            if actual_flags != expected:
                errors["insurance_at_benefit"] = actual_flags
            row["quarters_at_benefit"] = earned
            if reported != earned:
                errors["quarters_at_benefit"] = reported
        amounts = calculate_path(person, family, ours["insured"], errors=errors, observed=observed)
        row["annual_ours"] = amounts.pop("annual")
        if family != "recompute":
            row["exact"] = amounts.pop("exact")
        ours.update(amounts)
    except gross.FamilyConfigurationUnsupported as exc:
        row["refusal"] = exc.reason.value
    except CALCULATION_ERRORS as exc:
        errors["ours"] = repr(exc)
        if "Unreadable search" in str(exc):
            row["limits"].append(str(exc))

    result, valid = observe(person, directory, run_id)
    if not valid:
        errors["input"] = True
    row.update(
        status=result["status"], raw_output=result["raw_output"], messages=result["messages"]
    )
    audit = row["checks"] = {
        "expected": {},
        "indexed_years": 0,
        "index_witness": False,
        "mismatches": errors,
    }
    if result["status"] != "ran":
        errors["ssa"] = result["status"]
        return row
    try:
        row["methods"] = [r["method"] for r in result["benefits"]]
        ssa = row["ssa"] = {
            "insured": result["insured_status"]["combined"],
            **printed(result, family),
        }
        if family == "recompute":
            row["retirement"] = printed(result, "retired")
        annual_evidence(person, row, result, directory, observed)
        ordinary = rebuild(person, row)
        if ordinary:
            row["wage_only"] = displayed(ordinary)
    except CALCULATION_ERRORS as exc:
        errors["check"] = repr(exc)
    audit["mismatches"].update(errors)
    if not audit["mismatches"]:
        row["bucket"] = classify(ours, ssa, "refusal" in row)
    return row


def dates(p):
    return [p.claim, *(date(y, 1, 1) for y in range(p.claim.year + 1, p.benefit.year + 1))]


def displayed(amounts):
    return {k: v for k, v in amounts.items() if k not in ("annual", "exact")}


def calculate_path(p, family, insured, *, errors=None, observed=None, **kwargs):
    def payment(person):
        with rankings() as calls:
            amounts = calculate(person, family, **kwargs)
        try:
            check_rankings(person, family, calls, observed)
        except ValueError as exc:
            if errors is None:
                raise
            errors["engine_indexed"] = str(exc)
        return amounts

    amounts = payment(p)
    if family != "recompute":
        history = []
        for day in dates(p):
            try:
                item = amounts if day == p.benefit else payment(replace(p, benefit=day))
            except gross.FamilyConfigurationUnsupported as exc:
                raise ValueError(f"Missing engine payment at {day}") from exc
            history.append(dict(item, year=day.year, month=day.month, insured=insured))
        amounts["annual"] = history
    return amounts


def rebuild(person, row, changes=(), *, engine=False):
    source = "expected" if engine else "observed_or_inferred"
    aime = row["checks"].get(source, {}).get("aime")
    if aime is None:
        return None
    history = row["annual_aimes"]
    if engine:
        # checks.check independently ranks the engine's unrounded indexed years.
        history = [
            (year, award["checks"][source]["aime"])
            for (year, _), award in zip(history, row["annual_ssa"], strict=True)
        ]
    rules = frozenset(changes)
    if row["family"] == "recompute":
        return wage.alternative(person, aime, rules, history)
    final = wage.alternative(person, aime, rules)
    final["annual"] = [
        dict(
            wage.alternative(replace(person, benefit=day), average, rules),
            year=day.year,
            month=day.month,
        )
        for day, (_, average) in zip(dates(person), history, strict=True)
    ]
    return final


def annual_evidence(p, row, final, directory, observed):
    # piadata.cpp:1001 and 404.281–282 bound base years, not coverage.
    # Retain the actual earnings record for insured status and delayed credits.
    history = row["annual_aimes"] = []
    awards = row["annual_ssa"] = []
    rid = row["run_id"]
    errors = row["checks"]["mismatches"]
    schedule = dates(p)
    for day in dict.fromkeys([*schedule, p.benefit]):
        person = replace(p, benefit=day)
        try:
            folder, result = directory, final
            if day != p.benefit:
                folder = directory / "annual"
                result, valid = observe(person, folder, rid)
                if not valid or result["status"] != "ran":
                    raise ValueError(f"Missing SSA evidence at {day}")
            text = artifact(folder / "details.out", rid)
            try:
                audit = check(person, result, text, observed.get(day))
            except CALCULATION_ERRORS as exc:
                # A failed engine diagnostic cannot erase an observed SSA average.
                actual, _ = detail_values(text)
                audit = {"observed_or_inferred": actual, "mismatches": {"check": repr(exc)}}
            if day == p.benefit:
                row["checks"].update(audit)
            elif audit["mismatches"]:
                errors[str(day)] = audit["mismatches"]
            detail = award_detail(person, result, text)
            if detail["method"] == "N":
                row["limits"].append(
                    f"{day} transitional guarantee borrows SSA's PIA and family maximum."
                )
            if day == p.benefit:
                row["detail"] = detail
            if day in schedule:
                history.append([day.year, audit["observed_or_inferred"]["aime"]])
                awards.append(
                    {
                        "date": day.isoformat(),
                        "amounts": {
                            "insured": result["insured_status"]["combined"],
                            **printed(result, "retired"),
                        },
                        "methods": [r["method"] for r in result["benefits"]],
                        "raw_output": result["raw_output"],
                        "detail": detail,
                        "checks": audit,
                    }
                )
        except CALCULATION_ERRORS as exc:
            errors[str(day)] = repr(exc)
            row["limits"].append(f"{day} incomplete SSA evidence. PIA or dividend unchecked.")


def classify(ours, ssa, refused=False):
    if "insured" not in ours:
        return "refused_ours"
    if ours["insured"] != ssa["insured"]:
        return "open"
    if not ours["insured"]:
        return "not_insured"
    if refused:
        return "refused_ours"
    return "open"
