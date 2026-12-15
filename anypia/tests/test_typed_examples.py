"""Pin the typed path to SSA's own example records, not to our own decoder.

typed-examples.json holds a typed case for each of SSA's 31 example inputs
(the guide's 30 batch samples and the sample compiled into anypiatestdoc.cpp).
Each must encode to SSA's record text byte for byte, decode from it, and give
SSA's output for the raw text. Three checks do not depend on cases.py's
reader or writer at all: SSA's own report of the earnings it read for each
year, facts transcribed from the guide's prose, and hand-written golden
records.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ANYPIA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ANYPIA.parent))
from anypia.cases import (BenefitType, Case, DisabilityPeriod, Month, dumps, expected_beneficiaries,
                          from_dict, loads, to_dict)
from anypia.run_cases import current_run_id, read_artifact, require_run, run_case, run_raw

FIXTURES = Path(__file__).parent / "fixtures"
TYPED = json.loads((FIXTURES / "typed-examples.json").read_text())
BINARY = Path(os.environ.get("ANYPIA_BINARY", str(ANYPIA / "work/build/anypiab"))).resolve()
WORK = ANYPIA / "work/typed-examples"


def raw_examples() -> dict[str, str]:
    """SSA's record text, one LF-terminated case per example; no other normalization."""
    def records(name: str) -> str:
        return (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n").decode("ascii")

    raw = {}
    for case in re.split(r"(?m)(?=^01)", records("batch-examples.pia")):
        if case:
            raw[f"guide-{int(re.search(r'(?mi)^16Sample (\d+)\s*$', case)[1])}"] = case
    raw["embedded-source-sample"] = records("embedded-source-sample.pia")
    return raw


RAW = raw_examples()
KEYS = [f"guide-{number}" for number in range(1, 31)] + ["embedded-source-sample"]


def test_typed_fixture_covers_every_raw_example():
    assert sorted(TYPED) == sorted(RAW) == sorted(KEYS)


@pytest.mark.parametrize("key", KEYS)
def test_typed_encoder_writes_ssa_records(key):
    assert dumps(from_dict(TYPED[key])) == RAW[key]


@pytest.mark.parametrize("key", KEYS)
def test_typed_reader_reads_ssa_records(key):
    assert loads(RAW[key]) == from_dict(TYPED[key])


@pytest.mark.parametrize("key", KEYS)
def test_typed_fixture_is_canonical_json(key):
    assert to_dict(from_dict(TYPED[key])) == TYPED[key]


@pytest.mark.parametrize("supply_expected", [False, True])
def test_sample_23_requires_final_lf(monkeypatch, tmp_path, supply_expected):
    case = from_dict(TYPED["guide-23"])
    text = RAW["guide-23"]
    assert dumps(case) == text and text.endswith("\n")
    expected = expected_beneficiaries(case) if supply_expected else None
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Unterminated record reached SSA"))
    with pytest.raises(ValueError, match="final record.*line feed"):
        run_raw(text[:-1], BINARY, tmp_path, expected=expected)


@pytest.mark.parametrize("number, field", [
    (6, "disability"), (1, "extra_records"), (23, "family"), (23, "earnings_years"),
])
def test_present_collections_require_arrays(number, field):
    with pytest.raises(ValueError, match=field):
        from_dict({**TYPED[f"guide-{number}"], field: None})


@pytest.mark.parametrize("number, path, week", [
    (23, ("birth_date",), "1930-W03"),
    (26, ("death_date",), "2000W11"),
    (26, ("family", 0, "birth_date"), "1990-W07"),
    (26, ("family", 2, "onset"), "2001-W01"),
    (6, ("disability", 0, "onset"), "1995-W50"),
])
def test_dates_require_an_explicit_day(number, path, week):
    data = deepcopy(TYPED[f"guide-{number}"])
    target = data
    for key in path[:-1]:
        target = target[key]
    weekday = date.fromisoformat(target[path[-1]]).isoweekday()
    target[path[-1]] = week
    with pytest.raises(ValueError, match="day"):
        from_dict(data)
    target[path[-1]] = week + ("-" if "-" in week else "") + str(weekday)
    assert to_dict(from_dict(data)) == TYPED[f"guide-{number}"]


@pytest.mark.parametrize("name", [[], {}, "two\vlines", "two\flines", "two\x1clines", "two\x1dlines", "two\x1elines"],
                         ids=["array", "object", "vertical-tab", "form-feed", "file", "group", "record"])
def test_name_must_fit_one_record(name):
    with pytest.raises(ValueError, match="name"):
        from_dict({**TYPED["guide-23"], "name": name})


@pytest.mark.parametrize("separator", ["\n", "\r", "\v", "\f", "\x1c", "\x1d", "\x1e"],
                         ids=["line-feed", "carriage-return", "vertical-tab", "form-feed", "file", "group", "record"])
def test_extra_record_must_fit_one_record(separator):
    case = from_dict({**TYPED["guide-23"], "extra_records": ["17one"]})
    assert loads(dumps(case)) == case
    with pytest.raises(ValueError, match="Extra records"):
        from_dict({**TYPED["guide-23"], "extra_records": ["17two" + separator + "lines"]})


@pytest.mark.parametrize("field", ["earnings", "cessation_pia", "cessation_mfb"])
def test_typed_money_rejects_signed_zero(field):
    data = deepcopy(TYPED["guide-28"])
    if field == "earnings":
        data["earnings"]["1965"] = "-0.00"
    else:
        data["disability"][1][field] = "-0.00"
    with pytest.raises(ValueError, match="money"):
        from_dict(data)


def require_binary() -> None:
    if not BINARY.is_file():
        pytest.skip("Build source with anypia/build.sh before executing SSA examples")


def test_maximum_earnings_produce_wide_mfb(tmp_path):
    require_binary()
    case = Case("000777888", date(2020, 4, 20), "male", BenefitType.RETIREMENT, Month(2087, 4), {},
                earnings_years=(2042, 2086), extra_records=("20" + "1" * 45, "402026111"))
    result = run_case(case, BINARY, tmp_path)
    assert result["raw_output"] == "000-77-7888 04/20/202070859.20124006.9070859.00  67 and  0 months L T\n"
    assert result["status"] == "ran", result["messages"]
    assert result["primary_insurance_amount"] == "70859.20"
    assert result["maximum_family_benefit"] == "124006.90"
    assert result["benefits"][0]["benefit"] == "70859.00"


def without_report_date(details: str) -> str:
    """Drop only the run date, on line six in stock details.out files."""
    return re.sub(r"(?m)^ +[A-Z][a-z]+ \d{1,2}, \d{4}\n", "", details, count=1)


@pytest.mark.parametrize("key", KEYS)
def test_typed_case_gives_ssa_output_of_raw_case(key):
    require_binary()
    case = from_dict(TYPED[key])
    typed = run_case(case, BINARY, WORK / key / "typed", timeout=120)
    raw = run_raw(RAW[key], BINARY, WORK / key / "raw", timeout=120, expected=expected_beneficiaries(case))
    require_run(typed, current_run_id(WORK / key / "typed"))
    require_run(raw, current_run_id(WORK / key / "raw"))
    assert typed["status"] == raw["status"] == "ran", (typed["messages"], raw["messages"])
    assert typed["raw_output"] == raw["raw_output"]
    typed_details = read_artifact(WORK / key / "typed/details.out", typed["run_id"])
    raw_details = read_artifact(WORK / key / "raw/details.out", raw["run_id"])
    assert typed_details.strip() and raw_details.strip(), "Empty details.out"
    assert without_report_date(typed_details) == without_report_date(raw_details)


def regular_earnings_table(details: str, case: Case) -> dict[int, Decimal]:
    """SSA's printed REGULAR EARNINGS by year (OnePage.cpp:84-102, 246-270).

    The table lists earnOasdiLimited, so an amount above that year's taxable
    maximum prints as the maximum. Years are two-digit and column-major from
    OnePage's firstyr; each is checked against the position-derived year.
    """
    section = details.split("R E G U L A R   E A R N I N G S", 1)[1]
    section = re.split(r"Dividend:|I N D E X E D|\n\s*\n\s*Eff\.", section, maxsplit=1)[0]
    # CONTRACT §4: PageOut groups integral digits in threes (NumPunct.h:26).
    entry = r"(?<!\S)([0-9]{2})\s+([0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2})(?=\s|$)"
    lines = [re.findall(entry, line) for line in section.splitlines()]
    lines = [tokens for tokens in lines if tokens]
    has_pre_1951_total = bool(lines) and len(lines[0]) == 1 and lines[0][0][0] == "50"
    if has_pre_1951_total:
        lines = lines[1:]
    first, last = case.earnings_years
    first_row = 1951 if has_pre_1951_total or first <= 1950 else 5 * ((first - 1) // 5) + 1
    last_row = 5 * ((last - 1) // 5) + 5
    count = (last_row - first_row + 1) // 5
    assert len(lines) == count and all(len(tokens) == 5 for tokens in lines), section
    table = {}
    for row, tokens in enumerate(lines):
        for column, (two_digit, amount) in enumerate(tokens):
            year = first_row + row + column * count
            assert int(two_digit) == year % 100, (year, two_digit)
            table[year] = Decimal(amount.replace(",", ""))
    return table


def entered_type_years(case: Case) -> list[int]:
    """Years whose record 20 type is 0 (entered); a missing digit reads as 0."""
    types = next((line[2:] for line in case.extra_records if line.startswith("20")), "")
    first, _ = case.entered_years
    return [year for year in case.earnings if (types[year - first] if year - first < len(types) else "0") == "0"]


WITH_ENTERED_EARNINGS = [key for key in KEYS if TYPED[key]["earnings"]]


def earnings_report(key: str) -> tuple[Case, str]:
    """Read only the report just produced for this case."""
    case = from_dict(TYPED[key])
    directory = WORK / key / "earnings"
    result = run_case(case, BINARY, directory, timeout=120)
    require_run(result, current_run_id(directory))
    assert result["status"] == "ran", result["messages"]
    return case, read_artifact(directory / "details.out", result["run_id"])


def ssa_earnings(key: str) -> tuple[Case, dict[int, Decimal]]:
    case, details = earnings_report(key)
    return case, regular_earnings_table(details, case)


# Post-1950 portion of AwbiDataNonFile::baseOasdiData, in dollars.
# vendor/oactobjs32/piadata/awbidtnf.cpp:48-68, five years per line from 1951.
OASDI_MAXIMUM = dict(enumerate((
    3600, 3600, 3600, 3600, 4200,
    4200, 4200, 4200, 4800, 4800,
    4800, 4800, 4800, 4800, 4800,
    6600, 6600, 7800, 7800, 7800,
    7800, 9000, 10800, 13200, 14100,
    15300, 16500, 17700, 22900, 25900,
    29700, 32400, 35700, 37800, 39600,
    42000, 43800, 45000, 48000, 51300,
    53400, 55500, 57600, 60600, 61200,
    62700, 65400, 68400, 72600, 76200,
    80400, 84900, 87000, 87900, 90000,
    94200, 97500, 102000, 106800, 106800,
    106800, 110100, 113700, 117000, 118500,
    118500, 127200, 128400, 132900, 137700,
    142800, 147000, 160200, 168600, 176100,
), start=1951))


def assert_earnings_echo(case: Case, table: dict[int, Decimal]) -> None:
    compared = [year for year in entered_type_years(case) if year >= 1951]
    assert compared, "no entered post-1950 year to compare"
    for year in compared:
        expected = min(case.earnings[year], OASDI_MAXIMUM[year])
        assert table[year] == expected, (year, table[year], expected)


@pytest.mark.parametrize("key", WITH_ENTERED_EARNINGS)
def test_ssa_reads_typed_earnings_at_their_years(key):
    """SSA must print each entered amount at its year, capped at that year's maximum."""
    require_binary()
    assert_earnings_echo(*ssa_earnings(key))


def test_sample_6_rejects_understated_1989_echo():
    case = from_dict(TYPED["guide-6"])
    assert case.earnings[1989] == Decimal("15050")
    with pytest.raises(AssertionError, match="1989"):
        assert_earnings_echo(case, {**case.earnings, 1989: Decimal("15000")})


@pytest.mark.parametrize("bad", ["4,800.009", "4,800.00E1"])
def test_sample_16_rejects_malformed_1963_echo(bad):
    require_binary()
    case, details = earnings_report("guide-16")
    table = regular_earnings_table(details, case)
    assert table[1963] == Decimal("4800.00")
    assert "63   4,800.00" in details
    with pytest.raises(AssertionError):
        regular_earnings_table(details.replace("63   4,800.00", "63   " + bad), case)


def test_earnings_check_compares_many_exact_years():
    """Guard the guard: the check above compares hundreds of nonzero amounts.

    On this build 432 entered years are compared and 429 print exactly; the
    other three print the year's taxable maximum (1963 $4,800, 1968 $7,800,
    2012 $110,100).
    """
    require_binary()
    exact_nonzero = total = 0
    for key in WITH_ENTERED_EARNINGS:
        case, table = ssa_earnings(key)
        for year in (year for year in entered_type_years(case) if year >= 1951):
            total += 1
            exact_nonzero += table[year] == case.earnings[year] != 0
    assert total >= 400 and exact_nonzero >= 300, (exact_nonzero, total)


def amounts(spec: dict[tuple[int, int], int]) -> dict[int, Decimal]:
    return {year: Decimal(amount) for (start, end), amount in spec.items() for year in range(start, end + 1)}


# Facts transcribed from the guide's example descriptions (PDF pages 65-75),
# checked against the typed fixtures. Entered earnings cover only the years
# the record rows hold; projections and record 20 supply the rest.
GUIDE_PROSE = {
    4: dict(birth_date=date(1960, 9, 2), entitlement=Month(2022, 9),
            earnings=amounts({(1990, 1990): 2000, (1991, 2000): 4000, (2001, 2010): 6000, (2011, 2011): 8000})),
    5: dict(birth_date=date(1965, 9, 10), death_month=Month(2017, 9), benefit_date=Month(2030, 9),
            family=[("D ", date(1970, 9, 10))],
            earnings=amounts({(1990, 1990): 1000, (1991, 2000): 2000, (2001, 2010): 3000, (2011, 2011): 4000})),
    6: dict(birth_date=date(1970, 1, 5), entitlement=Month(2037, 1),
            earnings={1986: Decimal(2412), 1987: Decimal(2412), 1988: Decimal(7132), 1989: Decimal(15050),
                      1990: Decimal(16125), 1991: Decimal(17200), 1992: Decimal(18275), 1993: Decimal(19350),
                      1994: Decimal(19350), 1995: Decimal(20425)},
            prior=dict(onset=date(1995, 12, 15), entitlement=Month(1996, 6), cessation=Month(2036, 12))),
    7: dict(birth_date=date(1918, 1, 15), entitlement=Month(1978, 1),
            earnings=amounts({(1941, 1954): 1000, (1955, 1965): 1560, (1966, 1972): 2000}),
            current=dict(onset=date(1977, 6, 15), waiting=Month(1977, 7))),
    9: dict(birth_date=date(1955, 9, 10), death_month=Month(2005, 9), benefit_date=Month(2014, 10),
            family=[("W ", date(1959, 9, 10))], widow_onset=date(2014, 4, 10),
            earnings=amounts({(1980, 1980): 1000, (1981, 1990): 2000, (1991, 2000): 3000, (2001, 2001): 4000})),
    13: dict(birth_date=date(1927, 8, 23), death_month=Month(1954, 3), benefit_date=Month(1992, 6),
             family=[("D ", date(1929, 1, 5))]),
    15: dict(birth_date=date(1931, 7, 15), benefit_date=Month(1994, 12),
             current=dict(onset=date(1982, 12, 27), waiting=Month(1983, 1), entitlement=Month(1983, 12)),
             prior=dict(onset=date(1976, 5, 5), waiting=Month(1976, 6), cessation=Month(1978, 12))),
    16: dict(birth_date=date(1932, 2, 14), benefit_date=Month(1994, 12),
             prior=dict(onset=date(1969, 11, 15), entitlement=Month(1970, 6), cessation=Month(1972, 2))),
    18: dict(birth_date=date(1962, 3, 10), entitlement=Month(2032, 3), benefit_date=Month(2050, 4),
             earnings_years=(1980, 2049), earnings={1996: Decimal(50000)}),
    21: dict(birth_date=date(1988, 1, 15), entitlement=Month(2033, 7), earnings_years=(2008, 2032),
             earnings={2018: Decimal(60000)}, current=dict(onset=date(2033, 1, 10))),
    22: dict(birth_date=date(1966, 1, 15), sex="female", entitlement=Month(1999, 1),
             current=dict(onset=date(1998, 7, 15))),
    26: dict(birth_date=date(1945, 1, 15), death_month=Month(2000, 3), benefit_date=Month(2001, 10),
             family=[("C ", date(1990, 2, 15)), ("C ", date(1990, 2, 15)), ("W ", date(1950, 1, 15))],
             widow_onset=date(2001, 1, 5)),
    27: dict(birth_date=date(1942, 1, 15), sex="female", benefit_date=Month(1988, 3),
             earnings=amounts({(1965, 1969): 500, (1970, 1979): 1000, (1980, 1984): 2000, (1985, 1987): 3000}),
             current=dict(onset=date(1967, 1, 15), waiting=Month(1972, 7))),
    28: dict(birth_date=date(1942, 1, 15), sex="female", entitlement=Month(1990, 1),
             earnings=amounts({(1965, 1969): 500, (1970, 1979): 1000, (1980, 1984): 2000, (1985, 1989): 3000}),
             current=dict(onset=date(1990, 1, 1)),
             prior=dict(onset=date(1967, 1, 15), entitlement=Month(1973, 1), cessation=Month(1988, 4),
                        cessation_pia=Decimal("440.30"), cessation_mfb=Decimal("673.20"))),
}


@pytest.mark.parametrize("number", sorted(GUIDE_PROSE), ids=lambda number: f"guide-{number}")
def test_typed_fixture_matches_guide_prose(number):
    facts = GUIDE_PROSE[number]
    case = from_dict(TYPED[f"guide-{number}"])
    assert case.birth_date == facts["birth_date"]
    assert case.sex == facts.get("sex", "male")
    for field in ("entitlement", "benefit_date", "earnings", "earnings_years"):
        if field in facts:
            assert getattr(case, field) == facts[field], field
    if "death_month" in facts:
        assert case.benefit_type == BenefitType.SURVIVOR
        assert Month(case.death_date.year, case.death_date.month) == facts["death_month"]
    if "family" in facts:
        assert [(member.bic, member.birth_date) for member in case.family] == facts["family"]
        assert all(member.entitlement == facts["benefit_date"] for member in case.family)
        widow = [member for member in case.family if member.bic.startswith("W")]
        assert [member.onset for member in widow] == ([facts["widow_onset"]] if widow else [])
    periods = list(case.disability)
    if "current" in facts:
        assert case.benefit_type == BenefitType.DISABILITY
        current = periods.pop(0)
        assert current.cessation is None
        for field, value in facts["current"].items():
            assert getattr(current, field) == value, field
    if "prior" in facts:
        prior = periods.pop(0)
        for field, value in facts["prior"].items():
            assert getattr(prior, field) == value, field
    assert periods == []


def test_golden_records_from_guide_prose_sample_6():
    """Build sample 6 from the guide's description and match SSA's records.

    The guide gives birth, entitlement, the ten earnings amounts in year order
    and the prior disability's onset, entitlement and cessation. The waiting
    month, cessation PIA/MFB and record 40 assumptions come from SSA's record,
    which the guide describes as "no benefit increases after December 2025"
    and "no average wage change after 2024".
    """
    facts = GUIDE_PROSE[6]
    case = Case("000000006", facts["birth_date"], "male", BenefitType.RETIREMENT, facts["entitlement"],
                facts["earnings"], disability=(DisabilityPeriod(
                    facts["prior"]["onset"], facts["prior"]["entitlement"], Month(1996, 1),
                    facts["prior"]["cessation"], Decimal("1672.10"), Decimal("2509.00")),),
                name="Sample 6", extra_records=("402026551",))
    assert dumps(case) == RAW["guide-6"]
    assert "22    2412.00    2412.00    7132.00   15050.00   16125.00   17200.00   18275.00   19350.00   19350.00   20425.00\n" in dumps(case)
