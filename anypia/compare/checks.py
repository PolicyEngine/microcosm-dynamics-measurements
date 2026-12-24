"""External checks against the one-page report. Never used for input preparation."""

import re
from fractions import Fraction

import wage
from adapter import credit_months, eligibility, reduction
from people import attained, cohort, distance
from pinned import PARAMS


def detail_values(text):
    _, _, section = text.partition("I N D E X E D   E A R N I N G S")
    table, _, tail = section.partition("Dividend:")
    values = {}
    for year, amount in re.findall(r"(?<!\S)(\d\d)\s+([\d,]+\.\d\d)", table):
        y = int(year)
        values[y + (1900 if y >= 51 else 2000)] = amount.replace(",", "")
    divisor = re.search(r"Divisor months:\s*(\d+)", tail)
    line = re.search(r"\d{1,2}/\d{4}\s+([\d,]+)\s+[\d,.]+\*?\s+(\d\.\d{5})", tail)
    if not divisor or not line:
        return {}, values
    return {
        "aime": int(line[1].replace(",", "")),
        "factor": line[2],
        "divisor": int(divisor[1]),
    }, values


def implicit_year(indexed, person):
    # The first changed wage identifies an index only if it can have
    # come from just one historical NAWI, at printed cent precision.
    for y in sorted(indexed):
        value = min(person.earnings.get(y, 0), wage.BASE.get(y, 0))
        if not value or indexed[y] == f"{value:.2f}":
            continue
        matches = [
            j + 2
            for j in range(max(y + 1, 1981), 2023)
            if f"{value * PARAMS.nawi[j] / PARAMS.nawi[y]:.2f}" == indexed[y]
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def implicit_months(factor, annual):
    if not factor:
        return None
    f = Fraction(factor)
    if f > 1:
        return [0, round((f - 1) * 12 / annual)]
    if f < Fraction(4, 5):
        return [36 + round((Fraction(4, 5) - f) * 240), 0]
    return [round((1 - f) * 180), 0]


def credit_rate(person):
    return Fraction(str(PARAMS.delayed_credit_annual_rate(cohort(person.birth))))


def expect(person):
    """Work out from the record what the report has to show."""
    rounded, divisor, _ = wage.indexed(person)
    _, _, unrounded = wage.indexed(person, True)
    expected = {"divisor": divisor, "aime": unrounded}
    if implicit_year({y: wage.money(a) for y, a in rounded.items()}, person):
        expected["benchmark"] = eligibility(person)
    if not person.death:
        expected["age"] = distance(attained(person.birth, 0), person.benefit)
        early = credits = 0
        if not person.onset:
            early = reduction(person.birth, person.claim)
            credits = credit_months(person)
        factor = (
            1
            - Fraction(min(36, early), 180)
            - Fraction(max(0, early - 36), 240)
            + credit_rate(person) * credits / 12
        )
        expected["factor"] = f"{float(factor):.5f}"
        expected["early_and_delayed"] = [early, credits]
    return expected


def verify_audit(person, audit):
    """Hold a saved audit to the record, so that no verdict rests on the audit's own word."""
    expected = expect(person)
    year = expected.get("benchmark")
    # SSA averages earnings rounded to the cent. Our code averages them unrounded.
    rounded, _, ssa = wage.indexed(person)
    unrounded, _, ours = wage.indexed(person, True)
    pairs = {str(y): [f"{unrounded[y]:.2f}", wage.money(a)] for y, a in rounded.items()}
    pennies = {k: pair for k, pair in {**pairs, "aime": [ours, ssa]}.items() if pair[0] != pair[1]}
    observed = expected | {"aime": ssa, "benchmark": year}
    if (
        audit["expected"] != expected
        or any(audit["observed_or_inferred"].get(k) != v for k, v in observed.items())
        or audit["eligibility"] != eligibility(person)
        or audit["index_witness"] != (year is not None)
        or audit.get("indexed_penny", {}) != pennies
    ):
        raise ValueError(f"The saved audit at {person.benefit} doesn't follow from the record")


def check(person, result, details, engine=None):
    actual, indexed = detail_values(details)
    year = eligibility(person)
    rounded, divisor, average = wage.indexed(person)
    raw, _, unrounded = wage.indexed(person, True)
    expected = expect(person)
    if not person.death:
        worker = result["benefits"][0]
        actual["age"] = worker["age_years"] * 12 + worker["age_months"]
        rate = credit_rate(person)
        actual["early_and_delayed"] = implicit_months(actual.get("factor"), rate)
    # Infer the benchmark independently of the AIME calculation.
    inferred = implicit_year(indexed, person)
    if inferred is not None:
        actual["benchmark"] = inferred
    mismatches = {k: [v, actual.get(k)] for k, v in expected.items() if v != actual.get(k)}
    # Both histories must be independently correct, including years outside
    # the top computation years. SSA pads its table with zeroes.
    pennies = {}
    for y in sorted(indexed.keys() | rounded.keys()):
        legal = wage.money(rounded.get(y, 0))
        if legal != indexed.get(y, "0.00"):
            mismatches.setdefault("indexed", {})[y] = [legal, indexed.get(y)]
        display = f"{raw.get(y, 0):.2f}"
        if display != legal:
            pennies[str(y)] = [display, legal]
    if (divisor, average) != (actual.get("divisor"), actual.get("aime")):
        mismatches["ssa_average"] = [divisor, average]
    if average != unrounded and actual.get("aime") == average:
        mismatches.pop("aime", None)
        pennies["aime"] = [unrounded, average]
    # Independently witness the same differences in the returned engine
    # history and OnePage.cpp output, without any reconstructed inputs.
    if engine is not None:
        history, engine_aime = engine
        differences = {}
        for y, value in history.items():
            displayed = f"{value:.2f}"
            printed = indexed.get(y, "0.00")
            if displayed != printed:
                differences[str(y)] = [displayed, printed]
        if engine_aime != actual.get("aime"):
            differences["aime"] = [engine_aime, actual.get("aime")]
        if differences != pennies:
            mismatches["indexed_evidence"] = differences
    return {
        **({"indexed_penny": pennies} if pennies else {}),
        "observed_or_inferred": actual,
        "expected": expected,
        "eligibility": year,
        "indexed_years": len(indexed),
        "index_witness": inferred is not None,
        "mismatches": mismatches,
    }


def input_matches(person, text):
    """Reconstruct the entire ASCII record stream from the facts (FORMAT)."""
    roles = {
        "spouse": "B ",
        "divorced": "B6",
        "spouse_in_care": "B2",
        "widow": "D ",
        "divorced_widow": "D6",
        "parent_in_care": "E ",
        "disabled_widow": "W ",
    }
    lines = [f"01999999999{int(person.sex == 'female')}{person.birth:%m%d%Y}"]
    claim = person.claim.strftime("%m%Y")
    kind = {"retirement": "1", "survivor": "2", "disability": "3"}[person.kind]
    if person.death:
        if min(m.start for m in person.relatives) != person.claim:
            return False
        lines.append(f"02{person.death:%m%d%Y}")
        claim = "000000"
    first, last = min(person.earnings), max(person.earnings)
    lines.extend([f"03{kind}{claim}", f"04{person.benefit:%m%Y}", f"06{first}{last}"])
    if person.onset:
        d = person.onset
        wait = d.year * 12 + d.month - (d.day == 1)
        lines.append(f"09{d:%m%d%Y}{claim}{wait % 12 + 1:02}{wait // 12}")
    wages = [person.earnings.get(y, 0) for y in range(first, last + 1)]
    for i in range(0, len(wages), 10):
        lines.append(str(22 + i // 10) + "".join(f"{w:11.2f}" for w in wages[i : i + 10]))
    children = 0
    for i, m in enumerate(person.relatives, 69):
        children += m.relationship == "child"
        role = roles.get(m.relationship, f"C{children}")
        onset = m.onset.strftime("%m%d%Y") if m.onset else ""
        lines.append(f"{i}{role}{m.birth:%m%d%Y}{m.start:%m%Y}{onset}")
    if first < 1978:
        lines.append("96" + "".join("4" if w >= 200 else "0" for w in wages[: 1978 - first]))
    return text == "\n".join(lines) + "\n"


def award_detail(person, result, text):
    # OnePage.cpp:145–169 prints the winning PIA method before piaCal3's
    # beneficiary-specific W override, even on widow-only records.
    (line,) = re.findall(r"^ *([0-9]{2}/[0-9]{4} .*)$", text, re.MULTILINE)
    when, _, pia, _, *rest = line.replace(",", "").split()
    title = re.findall(r"^ *\*Based on (.+)$", text, re.MULTILINE)
    if pia.endswith("*"):
        [name] = title
        method = {"Special Minimum": "C", "Transitional Guarantee (1977 Act)": "N"}[name.strip()]
    elif title:
        raise ValueError("Conflicting SSA method")
    else:
        # PiaCal::setHighPia finds no method when every amount is zero.
        method = "L" if Fraction(pia) else " "
    if (
        when != person.benefit.strftime("%m/%Y")
        or pia.rstrip("*") != result["primary_insurance_amount"]
    ):
        raise ValueError("SSA detail date or PIA")
    # OnePage.cpp prints each applicable non-wage PIA, even if it loses.
    detail = {"method": method, "pias": {}, "dividends": []}
    for record in text.replace(",", "").splitlines():
        if " PIA:" in record:
            name, amount = record.strip().split(" PIA:")
            if name in detail["pias"] or not re.fullmatch(r" *[0-9]+[.]\d\d *", amount):
                raise ValueError(f"Invalid {name} PIA")
            detail["pias"][name] = amount.strip()
        if "Dividend:" in record:
            match = re.fullmatch(r" *Dividend: +([0-9]+[.]\d\d) +Divisor months: +(\d+) *", record)
            if not match:
                raise ValueError("Invalid dividend")
            detail["dividends"].append([match[1], int(match[2])])
    (years,) = re.findall(r"Years of coverage for special minimum: +(\d+)", text)
    detail["coverage_years"] = int(years)
    if not person.death:
        worker, maximum = rest
        if maximum.rstrip("*") != result["maximum_family_benefit"]:
            raise ValueError("SSA detail maximum")
        detail["worker_exact"] = worker.rstrip("*")
    rows = re.findall(r"^ *Family Member (.+)$", text, re.MULTILINE)
    members = [r for r in result["benefits"] if r["role"] != "worker"]
    for i, (line, row) in enumerate(zip(rows, members, strict=True), 1):
        amounts = result["primary_insurance_amount"], result["maximum_family_benefit"]
        fields = str(i), *amounts, row["full_benefit"], row["benefit"], row["method"], row["bic"]
        # OnePage.cpp:217–229 leaves a gap where a relative has no method.
        if line.replace(",", "").split() != " ".join(fields).split():
            raise ValueError("SSA family detail")
    return detail
