"""Typed, lossless core of SSA Detailed Calculator's fixed-width .pia format.

Only the standard library is used. See FORMAT.md for the supported subset,
source references, and the distinction between combined and granular insurance.
Money is Decimal; JSON represents money as decimal strings, never binary floats.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import IntEnum
import random
import re
from typing import Iterable


class BenefitType(IntEnum):
    RETIREMENT = 1
    SURVIVOR = 2
    DISABILITY = 3


class ProjectionType(IntEnum):
    """Record 07/08 projection indicator (include/EarnProject.h:37-41).

    SSA's value 0 (no projection) is represented by omitting the projection.
    """

    AVERAGE_WAGE = 1
    CONSTANT = 2


# Record numbers that the typed fields own. Every other record passes through
# verbatim as Case.extra_records.
TYPED_RECORDS = frozenset({1, 2, 3, 4, 6, 7, 8, 9, 10, 16, *range(22, 30), *range(69, 84)})


@dataclass(frozen=True, order=True)
class Month:
    year: int
    month: int

    def __post_init__(self) -> None:
        date(self.year, self.month, 1)

    def add(self, months: int) -> Month:
        year, month = divmod(self.year * 12 + self.month - 1 + months, 12)
        return Month(year, month + 1)

    def wire(self) -> str:
        return f"{self.month:02d}{self.year:04d}"

    def iso(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    @classmethod
    def parse(cls, text: str) -> Month:
        if not re.fullmatch(r"[0-9]{6}", text):
            raise ValueError(f"Expected MMYYYY, got {text!r}")
        return cls(int(text[2:]), int(text[:2]))

    @classmethod
    def from_iso(cls, text: str) -> Month:
        if not isinstance(text, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", text):
            raise ValueError(f"Expected YYYY-MM, got {text!r}")
        year, month = text.split("-")
        return cls(int(year), int(month))


def money(value: Decimal | str | int) -> Decimal:
    if isinstance(value, str):
        _decimal_string(value)
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"Expected a decimal amount: {value!r}") from error
    if not amount.is_finite() or amount.is_signed() or amount != amount.quantize(Decimal(".01")):
        raise ValueError(f"Expected nonnegative money with at most two decimals: {value!r}")
    return amount.quantize(Decimal(".01"))


def _percent(value: Decimal | str | int) -> Decimal:
    if isinstance(value, str):
        _decimal_string(value)
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"Expected a decimal percentage: {value!r}") from error
    if not amount.is_finite() or amount != amount.quantize(Decimal(".01")):
        raise ValueError(f"Expected a percentage with at most two decimals: {value!r}")
    amount = amount.quantize(Decimal(".01"))
    if len(f"{amount:6.2f}") > 6:
        raise ValueError(f"Projection percentage exceeds six columns: {value!r}")
    return amount


def _date_wire(value: date) -> str:
    return f"{value.month:02d}{value.day:02d}{value.year:04d}"


def _parse_date(text: str) -> date:
    if not re.fullmatch(r"[0-9]{8}", text):
        raise ValueError(f"Expected MMDDYYYY, got {text!r}")
    return date(int(text[4:]), int(text[:2]), int(text[2:4]))


@dataclass(frozen=True)
class Projection:
    """Backward (record 07) or forward (record 08) earnings projection.

    ``year`` is the first (backward) or last (forward) year of entered
    earnings: piadata/piareadAny.cpp:111-150 sets EarnProject's first or last
    year from it, and earnings rows 22-29 index from that entered span.
    """

    kind: ProjectionType
    percent: Decimal
    year: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", ProjectionType(self.kind))
        object.__setattr__(self, "percent", _percent(self.percent))
        if not isinstance(self.year, int) or not 1937 <= self.year <= 2100:
            raise ValueError("Projection year must lie within 1937..2100")

    def wire(self) -> str:
        return f"{int(self.kind)}{self.percent:6.2f}{self.year:04d}"

    @classmethod
    def parse(cls, text: str) -> Projection:
        if not re.fullmatch(r"[12][ 0-9.+-]{6}[0-9]{4}", text):
            raise ValueError(f"Expected projection type, six-column percent and year, got {text!r}")
        projection = cls(ProjectionType(int(text[0])), _percent(text[1:7].strip()), int(text[7:]))
        if projection.wire() != text:
            raise ValueError(f"Projection percent is not in the canonical %6.2f form: {text!r}")
        return projection


@dataclass(frozen=True)
class DisabilityPeriod:
    onset: date
    entitlement: Month
    waiting: Month
    cessation: Month | None = None
    cessation_pia: Decimal = Decimal("0.00")
    cessation_mfb: Decimal = Decimal("0.00")

    def __post_init__(self) -> None:
        object.__setattr__(self, "cessation_pia", money(self.cessation_pia))
        object.__setattr__(self, "cessation_mfb", money(self.cessation_mfb))
        if any(len(f"{amount:.2f}") > 10 for amount in (self.cessation_pia, self.cessation_mfb)):
            raise ValueError("Disability cessation amount exceeds ten columns")
        if self.cessation is None and (self.cessation_pia or self.cessation_mfb):
            raise ValueError("Disability cessation amounts require a cessation month")


@dataclass(frozen=True)
class FamilyMember:
    bic: str
    birth_date: date
    entitlement: Month
    onset: date | None = None

    def __post_init__(self) -> None:
        bic = self.bic.ljust(2)
        if len(bic) != 2 or bic[0] not in "BCDEW" or not bic[1].isascii() or not bic[1].isprintable():
            raise ValueError("BIC must be a two-character life/survivor beneficiary code")
        if bic[0] == "W" and self.onset is None:
            raise ValueError("Disabled widow(er) BIC W requires an onset date")
        if bic[0] != "W" and self.onset is not None:
            raise ValueError("Family-member onset is stored only for BIC W")
        object.__setattr__(self, "bic", bic)


@dataclass(frozen=True)
class Case:
    """One worker and family in the typed subset of SSA's batch format.

    ``earnings_years`` is record 06, the worker's earnings span. ``earnings``
    holds the entered annual amounts written as rows 22-29. Those rows cover
    the entered span: record 07's year to record 08's year when projections
    are present, otherwise record 06's span. ``earnings`` may be empty only
    when ``earnings_years`` is given; the case then writes no rows, as SSA's
    own sample cases do when record 20 marks every year as maximum or low.
    """

    ssn: str
    birth_date: date
    sex: str
    benefit_type: BenefitType
    entitlement: Month | None
    earnings: dict[int, Decimal]
    benefit_date: Month | None = None
    death_date: date | None = None
    disability: tuple[DisabilityPeriod, ...] = ()
    family: tuple[FamilyMember, ...] = ()
    name: str = ""
    extra_records: tuple[str, ...] = ()
    earnings_years: tuple[int, int] | None = None
    backward_projection: Projection | None = None
    forward_projection: Projection | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.ssn, str) or not re.fullmatch(r"[0-9]{9}", self.ssn):
            raise ValueError("Use a nine-digit synthetic SSN identifier")
        if self.sex not in ("male", "female"):
            raise ValueError("SSA's format supports male/female worker sex")
        kind = BenefitType(self.benefit_type)
        object.__setattr__(self, "benefit_type", kind)
        if kind == BenefitType.SURVIVOR:
            if self.entitlement is not None:
                raise ValueError("SSA ignores worker entitlement for survivors; use family entitlements")
            if self.death_date is None or self.benefit_date is None or not self.family:
                raise ValueError("Survivor requires death date, benefit month, and family")
        elif self.entitlement is None:
            raise ValueError("Retirement/disability requires worker entitlement")
        if kind == BenefitType.DISABILITY and not self.disability:
            raise ValueError("Disability requires a disability period")
        if len(self.disability) > 2 or len(self.family) > 15:
            raise ValueError("SSA supports two disability periods and fifteen family members")
        if any(period.cessation is None and (kind != BenefitType.DISABILITY or index)
               for index, period in enumerate(self.disability)):
            raise ValueError("A prior disability period requires cessation")
        if kind == BenefitType.DISABILITY and self.disability[0].cessation is not None:
            # parseDisab1 reads cessation month, PIA and MFB only when the
            # benefit type is not disability (piadata/piaread.cpp:480-489).
            raise ValueError("SSA's reader skips cessation fields on a current disability period; omit them")
        if not all(item is None or isinstance(item, Projection) for item in (self.backward_projection, self.forward_projection)):
            raise ValueError("Projections must be Projection values or None")
        self._normalize_earnings()
        if not isinstance(self.name, str) or not self.name.isascii():
            raise ValueError("Worker name must be an ASCII string")
        if self.name and self.name.splitlines() != [self.name]:
            raise ValueError("Worker name must fit one record")
        seen_extra: set[int] = set()
        for line in self.extra_records:
            if not isinstance(line, str) or len(line) < 2 or not line.isascii() or not line[:2].isdigit() or line.splitlines() != [line]:
                raise ValueError("Extra records must include a two-digit type and no line break")
            number = int(line[:2])
            if number in seen_extra:
                raise ValueError("Extra record types must be unique")
            seen_extra.add(number)
            if number in TYPED_RECORDS:
                raise ValueError(f"Extra record {number:02d} duplicates a typed field")
            if not 5 <= number <= 97:
                raise ValueError("Extra record number is outside the vendor format")
        object.__setattr__(self, "extra_records", tuple(sorted(self.extra_records, key=lambda line: int(line[:2]))))

    def _normalize_earnings(self) -> None:
        supplied = {}
        for year, amount in self.earnings.items():
            if not isinstance(year, int):
                raise ValueError(f"Earnings years must be integers, got {year!r}")
            supplied[year] = money(amount)
        if self.earnings_years is None:
            if not supplied:
                raise ValueError("Supply at least one earnings year, or give earnings_years explicitly")
            span = (min(supplied), max(supplied))
        else:
            span = tuple(self.earnings_years)
            if len(span) != 2 or not all(isinstance(year, int) for year in span):
                raise ValueError("earnings_years must be a (first, last) pair of integer years")
        first, last = span
        if first > last or first < 1937 or last > 2100 or last - first >= 80:
            raise ValueError("Earnings must be an at-most-80-year span within 1937..2100")
        object.__setattr__(self, "earnings_years", (first, last))
        entered_first, entered_last = self.entered_years
        if not first <= entered_first <= entered_last <= last:
            raise ValueError("Projection years must lie within record 06's span, backward before forward")
        if any(not entered_first <= year <= entered_last for year in supplied):
            raise ValueError("Entered earnings must lie within the entered span set by records 06-08")
        # Missing entered years are explicitly zero; this is canonical in .pia.
        earnings = {year: supplied.get(year, Decimal("0.00")) for year in range(entered_first, entered_last + 1)} if supplied else {}
        if any(len(f"{amount:.2f}") > 11 for amount in earnings.values()):
            raise ValueError("Earnings exceed the source's eleven-column field")
        object.__setattr__(self, "earnings", earnings)

    @property
    def entered_years(self) -> tuple[int, int]:
        """EarnProject's span: the years rows 22-29 and record 20 index from."""
        first, last = self.earnings_years
        return (self.backward_projection.year if self.backward_projection else first,
                self.forward_projection.year if self.forward_projection else last)


def dumps(case: Case) -> str:
    """Serialize one case. Every record ends in a newline, including the last.

    Record layouts follow SSA's own writer (piadata/piawrite.cpp and
    piawriteAny.cpp), including ``032000000`` for a survivor, whose worker
    entitlement SSA writes as zeros and never reads.
    """
    records = [f"01{case.ssn}{int(case.sex == 'female')}{_date_wire(case.birth_date)}"]
    if case.death_date:
        records.append("02" + _date_wire(case.death_date))
    records.append(f"03{int(case.benefit_type)}" + (case.entitlement.wire() if case.entitlement else "000000"))
    if case.benefit_date:
        records.append("04" + case.benefit_date.wire())
    first, last = case.earnings_years
    records.append(f"06{first:04d}{last:04d}")
    if case.backward_projection:
        records.append("07" + case.backward_projection.wire())
    if case.forward_projection:
        records.append("08" + case.forward_projection.wire())
    for index, period in enumerate(case.disability):
        row = f"{9 + index:02d}" + _date_wire(period.onset) + period.entitlement.wire() + period.waiting.wire()
        if period.cessation:
            row += period.cessation.wire() + f"{period.cessation_pia:10.2f}{period.cessation_mfb:10.2f}"
        elif case.benefit_type != BenefitType.DISABILITY or index:
            raise ValueError("A prior disability period requires cessation")
        records.append(row)
    if case.name:
        records.append("16" + case.name)
    if case.earnings:
        entered_first, entered_last = case.entered_years
        for index, start in enumerate(range(entered_first, entered_last + 1, 10)):
            records.append(f"{22 + index:02d}" + "".join(f"{case.earnings[year]:11.2f}" for year in range(start, min(start + 10, entered_last + 1))))
    for index, member in enumerate(case.family):
        records.append(f"{69 + index:02d}{member.bic}" + _date_wire(member.birth_date) + member.entitlement.wire() + (_date_wire(member.onset) if member.onset else ""))
    records.extend(case.extra_records)
    records.sort(key=lambda line: int(line[:2]))
    return "\n".join(records) + "\n"


def loads(text: str) -> Case:
    """Accept exactly one serialization, allowing CRLF for LF (CONTRACT §3)."""
    if not isinstance(text, str) or not text.endswith("\n"):
        raise ValueError("The final record must end with a line feed (LF)")
    text = text.replace("\r\n", "\n")
    case = _parse_case(text)
    if dumps(case) != text:
        raise ValueError("Noncanonical calculator input: records differ from the typed serialization")
    return case


def _parse_case(text: str) -> Case:
    lines = text.splitlines()
    if not lines or not lines[0].startswith("01") or any(not line for line in lines):
        raise ValueError("A case must start with record 01 and contain no blank records")
    values: dict[int, str] = {}
    extra: list[str] = []
    previous_number = 0
    for line in lines:
        if len(line) < 2 or not line.isascii() or not line[:2].isdigit():
            raise ValueError(f"Invalid record: {line!r}")
        number = int(line[:2])
        if number in values:
            raise ValueError(f"Duplicate record {number:02d}")
        if number < previous_number:
            raise ValueError("Typed adapter requires increasing record-number order")
        previous_number = number
        values[number] = line[2:]
        if number not in TYPED_RECORDS:
            extra.append(line)
    try:
        identity, benefit, years = values[1], values[3], values[6]
        if len(identity) != 18 or identity[9] not in "01" or not re.fullmatch(r"[0-9]{8}", years):
            raise ValueError("Malformed identity/years record")
        kind = BenefitType(int(benefit[0]))
        if kind == BenefitType.SURVIVOR:
            if benefit != "2000000":
                raise ValueError("A survivor's record 03 must be 2000000; SSA ignores the entitlement field")
            entitlement = None
        else:
            if len(benefit) != 7:
                raise ValueError("Record 03 must be a benefit type and MMYYYY entitlement")
            entitlement = Month.parse(benefit[1:])
        first, last = int(years[:4]), int(years[4:])
        backward = Projection.parse(values[7]) if 7 in values else None
        forward = Projection.parse(values[8]) if 8 in values else None
        entered_first = backward.year if backward else first
        entered_last = forward.year if forward else last
        if 10 in values and 9 not in values:
            raise ValueError("Record 10 requires record 09")
        present_rows = {number for number in values if 22 <= number <= 29}
        expected_rows = set(range(22, 22 + max(0, entered_last - entered_first) // 10 + 1))
        if present_rows and present_rows != expected_rows:
            raise ValueError("Earnings rows do not match the entered year span")
        earnings = {}
        if present_rows:
            for index, start in enumerate(range(entered_first, entered_last + 1, 10)):
                row = values[22 + index]
                count = min(10, entered_last - start + 1)
                if len(row) != count * 11:
                    raise ValueError("Earnings row has the wrong fixed width")
                for offset in range(count):
                    earnings[start + offset] = money(row[offset * 11:(offset + 1) * 11].strip())
        periods = []
        for number in (9, 10):
            if number not in values:
                continue
            row = values[number]
            if len(row) not in (20, 46):
                raise ValueError("Expected twenty- or forty-six-column disability record")
            periods.append(DisabilityPeriod(_parse_date(row[:8]), Month.parse(row[8:14]), Month.parse(row[14:20]), Month.parse(row[20:26]) if len(row) == 46 else None, money(row[26:36].strip()) if len(row) == 46 else Decimal(0), money(row[36:46].strip()) if len(row) == 46 else Decimal(0)))
        family = []
        for number in range(69, 84):
            if number not in values:
                continue
            if number != 69 + len(family):
                raise ValueError("Family records must be consecutive from 69")
            row = values[number]
            if len(row) != (24 if row.startswith("W") else 16):
                raise ValueError("Family record has the wrong fixed width")
            family.append(FamilyMember(row[:2], _parse_date(row[2:10]), Month.parse(row[10:16]), _parse_date(row[16:24]) if row.startswith("W") else None))
        return Case(identity[:9], _parse_date(identity[10:]), "female" if identity[9] == "1" else "male", kind, entitlement, earnings, Month.parse(values[4]) if 4 in values else None, _parse_date(values[2]) if 2 in values else None, tuple(periods), tuple(family), values.get(16, ""), tuple(extra), (first, last), backward, forward)
    except (KeyError, IndexError) as error:
        raise ValueError(f"Missing or incomplete required record: {error}") from error


def dumps_many(cases: Iterable[Case]) -> str:
    return "".join(dumps(case) for case in cases)


def loads_many(text: str) -> list[Case]:
    # Preserve the original separators and final terminator for the same gate.
    return [loads(group) for group in re.split(r"(?m)(?=^01)", text) if group]


def _projection_dict(projection: Projection | None) -> dict | None:
    if projection is None:
        return None
    return {"kind": projection.kind.name.lower(), "percent": str(projection.percent), "year": projection.year}


def to_dict(case: Case) -> dict:
    return {
        "ssn": case.ssn, "birth_date": case.birth_date.isoformat(), "sex": case.sex,
        "benefit_type": case.benefit_type.name.lower(), "entitlement": case.entitlement.iso() if case.entitlement else None,
        "earnings_years": list(case.earnings_years),
        "backward_projection": _projection_dict(case.backward_projection),
        "forward_projection": _projection_dict(case.forward_projection),
        "earnings": {str(year): str(amount) for year, amount in case.earnings.items()},
        "benefit_date": case.benefit_date.iso() if case.benefit_date else None,
        "death_date": case.death_date.isoformat() if case.death_date else None,
        "disability": [{"onset": p.onset.isoformat(), "entitlement": p.entitlement.iso(), "waiting": p.waiting.iso(), "cessation": p.cessation.iso() if p.cessation else None, "cessation_pia": str(p.cessation_pia), "cessation_mfb": str(p.cessation_mfb)} for p in case.disability],
        "family": [{"bic": m.bic, "birth_date": m.birth_date.isoformat(), "entitlement": m.entitlement.iso(), "onset": m.onset.isoformat() if m.onset else None} for m in case.family],
        "name": case.name, "extra_records": list(case.extra_records),
    }


_CASE_KEYS = {"ssn", "birth_date", "sex", "benefit_type", "entitlement", "earnings_years", "backward_projection",
              "forward_projection", "earnings", "benefit_date", "death_date", "disability", "family", "name",
              "extra_records"}
_CASE_REQUIRED = {"ssn", "birth_date", "sex", "benefit_type", "earnings"}
_DISABILITY_KEYS = {"onset", "entitlement", "waiting", "cessation", "cessation_pia", "cessation_mfb"}
_FAMILY_KEYS = {"bic", "birth_date", "entitlement", "onset"}
_PROJECTION_KEYS = {"kind", "percent", "year"}


def _check_keys(value: object, allowed: set[str], required: set[str], where: str) -> dict:
    """Reject misspelled or missing keys, which would otherwise default silently."""
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a JSON object")
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"Unknown {where} key(s): {', '.join(sorted(map(str, unknown)))}")
    missing = required - set(value)
    if missing:
        raise ValueError(f"Missing {where} key(s): {', '.join(sorted(missing))}")
    return value


def _decimal_string(value: object) -> str:
    # Decimal also accepts booleans, floats and (sign, digits, exponent) lists.
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"Expected a decimal string, got {value!r}")
    return value


def _earnings_from_dict(value: object) -> dict[int, Decimal]:
    if not isinstance(value, dict):
        raise ValueError("earnings must be a JSON object of year: amount")
    earnings = {}
    for year, amount in value.items():
        # Only one spelling per year can reach int(), so keys cannot collide.
        if not isinstance(year, str) or not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError(f"Expected a four-digit earnings year string, got {year!r}")
        earnings[int(year)] = money(_decimal_string(amount))
    return earnings


def _optional_month(value: str | None) -> Month | None:
    return None if value is None else Month.from_iso(value)


def _full_date(value: str, field: str) -> date:
    # fromisoformat can supply a weekday or ignore suffixes on compact dates.
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}(?:-[0-9]{2}-[0-9]{2}|[0-9]{4}|-W[0-9]{2}-[0-9]|W[0-9]{3})", value
    ):
        raise ValueError(f"{field} requires a date with an explicit day, got {value!r}")
    return date.fromisoformat(value)


def _optional_date(value: str | None, field: str) -> date | None:
    return None if value is None else _full_date(value, field)


def _projection_from_dict(value: dict | None, where: str) -> Projection | None:
    if value is None:
        return None
    value = _check_keys(value, _PROJECTION_KEYS, _PROJECTION_KEYS, where)
    return Projection(ProjectionType[value["kind"].upper()], _percent(_decimal_string(value["percent"])), value["year"])


def from_dict(value: dict) -> Case:
    """Read to_dict's JSON types. Only null or omission can leave a date unset."""
    value = _check_keys(value, _CASE_KEYS, _CASE_REQUIRED, "case")
    for field in ("family", "disability", "extra_records", "earnings_years"):
        if field in value and not isinstance(value[field], list):
            raise ValueError(f"{field} must be a JSON array")
    try:
        disability = [_check_keys(p, _DISABILITY_KEYS, {"onset", "entitlement", "waiting"}, "disability period")
                      for p in value.get("disability", [])]
        family = [_check_keys(m, _FAMILY_KEYS, {"bic", "birth_date", "entitlement"}, "family member")
                  for m in value.get("family", [])]
        years = value.get("earnings_years")
        return Case(
            value["ssn"], _full_date(value["birth_date"], "birth_date"), value["sex"], BenefitType[value["benefit_type"].upper()],
            _optional_month(value.get("entitlement")), _earnings_from_dict(value["earnings"]),
            _optional_month(value.get("benefit_date")), _optional_date(value.get("death_date"), "death_date"),
            tuple(DisabilityPeriod(
                _full_date(p["onset"], "disability onset"), Month.from_iso(p["entitlement"]), Month.from_iso(p["waiting"]),
                _optional_month(p.get("cessation")), money(_decimal_string(p.get("cessation_pia", "0"))),
                money(_decimal_string(p.get("cessation_mfb", "0"))),
            ) for p in disability),
            tuple(FamilyMember(m["bic"], _full_date(m["birth_date"], "family birth_date"), Month.from_iso(m["entitlement"]),
                               _optional_date(m.get("onset"), "family onset")) for m in family),
            value.get("name", ""), tuple(value.get("extra_records", ())),
            tuple(years) if years is not None else None,
            _projection_from_dict(value.get("backward_projection"), "backward_projection"),
            _projection_from_dict(value.get("forward_projection"), "forward_projection"),
        )
    except (KeyError, TypeError, AttributeError, InvalidOperation) as error:
        raise ValueError(f"Invalid typed case field: {error!r}") from error


def expected_beneficiaries(case: Case) -> list[dict]:
    """The benefit rows savecase() writes for this case, in order.

    anypiabdoc.cpp:283-329 writes one worker row unless the case is a survivor
    family, then one row per family record in input order. Every row carries
    the worker's SSN; family rows carry the member's birth date and BIC.
    """
    rows = []
    if case.benefit_type != BenefitType.SURVIVOR:
        rows.append({"role": "worker", "ssn": case.ssn, "birth_date": case.birth_date.isoformat(), "bic": "A "})
    rows.extend({"role": "family", "ssn": case.ssn, "birth_date": member.birth_date.isoformat(), "bic": member.bic}
                for member in case.family)
    return rows


_OUTPUT_HEAD = re.compile(r"^(\d{3}-\d{2}-\d{4}) (\d{2}/\d{2}/\d{4})")
_PRIMARY_TAIL = re.compile(r"^ +([0-9]+) and +([0-9]+) months? +(.) ([TF])$")
_FAMILY_TAIL = re.compile(r"^ (.) (.{2}) ([TF])$")
_METHOD_CODES = frozenset(" 578BCKLMNOSVWY")  # piadata/Pifc.cpp:24-75
_OUTPUT_MONEY = re.compile(r" *((?:0|[1-9][0-9]*)\.[0-9]{2}|-0\.00)")
# The only non-row line savecase() writes to the output file
# (vendor/anypiab/anypiabdoc.cpp:331-336). Errors go to stderr instead.
KNOWN_OUTPUT_MESSAGES = ("Need annual pre-1951 earnings in prior case",)


def _output_money(line: str, offset: int) -> tuple[str, int]:
    # setw(8) is a minimum. The second cent digit ends the field even when
    # the next amount starts immediately (anypiabdoc.cpp:286-289,319-324).
    match = _OUTPUT_MONEY.match(line, offset)
    if not match or match[0] != match[1].rjust(8):
        raise ValueError(f"Expected a padded fixed-point benefit at column {offset + 1}")
    return ("0.00" if match[1] == "-0.00" else match[1]), match.end()


def parse_output(text: str) -> dict:
    """Parse the unmodified non-Statement savecase() output, including messages.

    PIA/MFB/full/rounded amounts have minimum width eight and can abut
    without whitespace. Granular insured-status
    results are absent from SSA's output and explicitly remain None.

    A single known message may follow the last benefit row of the case.
    Anything else (a truncated or malformed row, a blank line, an
    unfinished last line) raises ValueError instead of becoming a message.
    """
    if text and not text.endswith("\n"):
        raise ValueError("Calculator output ends mid-line")
    benefits, messages = [], []
    for number, line in enumerate(text.splitlines(), 1):
        # savecase finishes the entire family loop before the one optional
        # message (anypiabdoc.cpp:315-336).
        if messages:
            raise ValueError(f"Output line {number} follows the final calculator message")
        if line in KNOWN_OUTPUT_MESSAGES:
            if not benefits:
                raise ValueError(f"Output line {number}: message {line!r} does not follow a benefit row")
            messages.append(line)
            continue
        head = _OUTPUT_HEAD.match(line)
        if not head:
            raise ValueError(f"Output line {number} is neither a benefit row nor a known calculator message: {line!r}")
        offset = head.end()
        try:
            pia, offset = _output_money(line, offset)
            mfb, offset = _output_money(line, offset)
            amount, offset = _output_money(line, offset)
            primary = _PRIMARY_TAIL.fullmatch(line[offset:])
            if primary:
                years, months = int(primary[1]), int(primary[2])
                if months > 11:  # misc/age.cpp:51-54,83-88
                    raise ValueError(f"Worker age months outside 0..11: {months}")
                unit = "month " if months == 1 else "months"
                tail = f" {years:3} and {months:2} {unit} {primary[3]} {primary[4]}"
                if years > 65535 or primary[0] != tail:  # CONTRACT §4, Age
                    raise ValueError("Invalid fixed-width worker age")
                row = {"role": "worker", "bic": "A ", "full_benefit": None, "benefit": amount,
                       "age_years": years, "age_months": months,
                       "method": primary[3], "insured": primary[4] == "T"}
            else:
                rounded, offset = _output_money(line, offset)
                family = _FAMILY_TAIL.fullmatch(line[offset:])
                if not family:
                    raise ValueError("Unknown family output tail")
                row = {"role": "family", "bic": family[2], "full_benefit": amount, "benefit": rounded,
                       "method": family[1], "insured": family[3] == "T"}
            if row["method"] not in _METHOD_CODES:
                raise ValueError(f"Unknown calculation method {row['method']!r}")
            if row["method"] == "W" and row["bic"][0] not in "DW":
                raise ValueError("Only a widow(er) can have calculation method W")
            row.update({"ssn": head[1].replace("-", ""), "birth_date": _parse_date(head[2].replace("/", "")).isoformat(),
                        "primary_insurance_amount": pia, "maximum_family_benefit": mfb})
            benefits.append(row)
        except Exception as error:
            raise ValueError(f"Could not parse calculator row {line!r}: {error}") from error
    amounts = {(row["primary_insurance_amount"], row["maximum_family_benefit"]) for row in benefits}
    if len(amounts) > 1:
        # A combined file can contain several workers; use the row values then.
        pia, mfb = None, None
    elif amounts:
        pia, mfb = next(iter(amounts))
    else:
        pia, mfb = None, None
    insurance = {row["insured"] for row in benefits}
    return {"primary_insurance_amount": pia, "maximum_family_benefit": mfb, "benefits": benefits,
            "insured_status": {"combined": next(iter(insurance)) if len(insurance) == 1 else None,
                               "fully": None, "currently": None, "disability": None}, "messages": messages}


def check_beneficiaries(parsed: dict, expected: list[dict]) -> list[str]:
    """Problems that make one case's parsed output incomplete or inconsistent.

    Compares the rows' role, SSN, birth date and BIC, in order, with the
    expected beneficiaries, and requires one PIA/MFB pair and insurance flag.
    """
    keys = ("role", "ssn", "birth_date", "bic")
    observed = [{key: row[key] for key in keys} for row in parsed["benefits"]]
    problems = []
    if not observed:
        return ["Calculator returned no benefit rows"]
    if observed != expected:
        missing = [row for row in expected if row not in observed]
        unexpected = [row for row in observed if row not in expected]
        problems.append(f"Benefit rows do not match the input's beneficiaries: expected {expected}, "
                        f"got {observed}; missing {missing}; unexpected {unexpected}")
    if parsed["primary_insurance_amount"] is None:
        problems.append("Benefit rows disagree on the worker's PIA or MFB")
    # anypiabdoc.cpp:260-268 computes insStat once, then writes it on
    # the worker and every family row at lines 313 and 328.
    if parsed["insured_status"]["combined"] is None:
        problems.append("Benefit rows disagree on the worker's insured status")
    # CONTRACT §4: piaCal3 copies one worker method, then overrides some widows.
    if len({row["method"] for row in parsed["benefits"] if row["method"] != "W"}) > 1:
        problems.append("Benefit rows disagree on the worker's calculation method")
    return problems


def generate_cases(count: int, seed: int = 0) -> Iterable[Case]:
    """Seeded, structurally valid families cycling retirement/disability/survivor.

    Years end by 2024 to avoid forecast assumptions. Earnings begin no earlier
    than 1978 so pre-1978 summary-quarter inputs are unnecessary. This generator
    samples ordinary positive covered earnings, not every statutory edge case.
    """
    if count < 0:
        raise ValueError("Count cannot be negative")
    rng = random.Random(seed)
    for index in range(count):
        kind = (BenefitType.RETIREMENT, BenefitType.DISABILITY, BenefitType.SURVIVOR)[index % 3]
        sex = rng.choice(("male", "female"))
        month, day = rng.randint(1, 12), rng.randint(2, 28)
        family: list[FamilyMember] = []
        disability: tuple[DisabilityPeriod, ...] = ()
        death = None
        if kind == BenefitType.RETIREMENT:
            birth_year = rng.randint(1950, 1954)
            # Begin after the 62nd birthday month; avoid a nominal age-62 year
            # paired with an earlier month that is actually age 61.
            age_months = rng.randint(62 * 12 + 1, min(70 * 12, (2024 - birth_year) * 12 + 12 - month))
            entitlement = Month(birth_year, month).add(age_months)
            benefit = None
            last_year = entitlement.year - 1
            if rng.random() < 0.5:
                family.append(FamilyMember("B ", date(birth_year - rng.randint(0, 3), month, day), entitlement))
        elif kind == BenefitType.DISABILITY:
            birth_year = rng.randint(1955, 1980)
            onset = date(rng.randint(max(2000, birth_year + 30), min(2023, birth_year + 60)), month, day)
            waiting = Month(onset.year, onset.month).add(1)
            entitlement = waiting.add(5)
            benefit = None
            last_year = onset.year - 1
            disability = (DisabilityPeriod(onset, entitlement, waiting),)
            if rng.random() < 0.6:
                family.append(FamilyMember("C1", date(entitlement.year - rng.randint(1, 16), month, day), entitlement))
        else:
            birth_year = rng.randint(1955, 1980)
            death = date(rng.randint(max(2000, birth_year + 30), min(2023, birth_year + 65)), month, day)
            entitlement = None
            benefit = Month(death.year, death.month).add(1)
            last_year = death.year - 1
            for child_index in range(rng.randint(1, 3)):
                family.append(FamilyMember(f"C{child_index + 1}", date(death.year - rng.randint(1, 15), month, day), benefit))
            if rng.random() < 0.5:
                family.append(FamilyMember("E ", date(birth_year + rng.randint(-3, 3), month, day), benefit))
        first_year = max(1978, birth_year + 22)
        earnings = {year: Decimal(rng.randint(500000, 11000000)) / 100 for year in range(first_year, last_year + 1)}
        yield Case(f"{index + 1:09d}", date(birth_year, month, day), sex, kind, entitlement, earnings,
                   benefit, death, disability, tuple(family), f"Generated {kind.name.lower()} {index + 1}")
