"""Properties exercise variable-width histories, optional dates, and families."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

import pytest
from hypothesis import given, settings, strategies as st


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cases import (BenefitType, Case, DisabilityPeriod, FamilyMember, Month,
                   Projection, ProjectionType, check_beneficiaries, dumps,
                   dumps_many, expected_beneficiaries, from_dict, generate_cases,
                   loads, loads_many, parse_output, to_dict)

BINARY = Path(os.environ.get("ANYPIA_BINARY", str(ROOT / "work/build/anypiab"))).resolve()


@st.composite
def typed_cases(draw):
    kind = draw(st.sampled_from(list(BenefitType)))
    birth = draw(st.dates(min_value=date(1940, 1, 1), max_value=date(1980, 12, 31)))
    first = draw(st.integers(1978, 2000))
    length = draw(st.integers(1, 50))
    cents = draw(st.lists(st.integers(0, 99999999), min_size=length, max_size=length))
    earnings = {first + offset: Decimal(value) / 100 for offset, value in enumerate(cents)}
    month = draw(st.integers(1, 12))
    entitlement = Month(2024, month)
    benefit = draw(st.one_of(st.none(), st.just(entitlement.add(5))))
    disability = ()
    death = None
    family = ()
    if kind == BenefitType.DISABILITY:
        onset = date(2023, 1, 15)
        disability = (DisabilityPeriod(onset, entitlement, Month(2023, 2)),)
    if draw(st.booleans()):
        disability = (DisabilityPeriod(date(2000, 2, 3), Month(2000, 8), Month(2000, 3), Month(2003, 3), Decimal("800.10"), Decimal("1200.50")),) + disability
        disability = disability[::-1]
    if kind == BenefitType.SURVIVOR:
        death = date(2023, 12, 15)
        benefit = Month(2024, month)
        entitlement = None
        member = FamilyMember(draw(st.sampled_from(["C1", "D ", "D6", "E "])), date(1950, 2, 3), benefit)
        family = (member,)
    elif draw(st.booleans()):
        family = (FamilyMember("B ", date(1950, 2, 3), entitlement), FamilyMember("C1", date(2010, 10, 1), entitlement))
    extras = ("131", "140", "201", "95200 20") if draw(st.booleans()) else ()
    # Records 07/08 move the entered span inside record 06's span; rows 22-29
    # then index from the entered span. Without rows, record 06 stands alone.
    last = first + length - 1
    backward = forward = None
    span = None
    if draw(st.booleans()):
        backward = Projection(draw(st.sampled_from(list(ProjectionType))), draw(st.decimals("-9.99", "99.99", places=2)), first)
        span = (first - draw(st.integers(0, 5)), last)
    if draw(st.booleans()):
        forward = Projection(draw(st.sampled_from(list(ProjectionType))), draw(st.decimals("0", "99.99", places=2)), last)
        span = ((span or (first, last))[0], last + draw(st.integers(0, 5)))
    if draw(st.booleans()):
        earnings = {}
        span = span or (first, last)
    return Case(draw(st.integers(1, 999999999)).__format__("09d"), birth,
                draw(st.sampled_from(["male", "female"])), kind, entitlement,
                earnings, benefit, death, disability, family, "Property case", extras,
                span, backward, forward)


@settings(max_examples=150, deadline=None)
@given(typed_cases())
def test_wire_and_json_round_trip(case):
    restored = loads(dumps(case))
    assert restored == case
    assert from_dict(to_dict(case)) == case
    assert dumps(restored) == dumps(case)


@settings(max_examples=35, deadline=None)
@given(st.lists(typed_cases(), min_size=1, max_size=6))
def test_multiple_case_record_boundaries(cases):
    assert loads_many(dumps_many(cases)) == cases


# deadline=None: this property checks determinism, not speed. Hypothesis' 200 ms
# default failed it on timing alone (291 ms and 303 ms on a first call, under
# 20 ms on the retry), which Hypothesis then reports as FlakyFailure.
@settings(deadline=None)
@given(st.integers(0, 100000))
def test_seed_reproduces_three_family_types(seed):
    left = list(generate_cases(9, seed))
    assert left == list(generate_cases(9, seed))
    assert {case.benefit_type for case in left} == set(BenefitType)
    assert all(loads(dumps(case)) == case for case in left)
    assert all(case.death_date is not None and case.family for case in left if case.benefit_type == BenefitType.SURVIVOR)


def test_sparse_earnings_become_explicit_zero():
    case = next(generate_cases(1))
    values = to_dict(case)
    values["earnings"] = {"2000": "100.00", "2002": "200.00"}
    sparse = from_dict(values)
    assert sparse.earnings[2001] == 0
    assert loads(dumps(sparse)) == sparse


@pytest.mark.parametrize("mutation", [lambda text: "\n".join("99" + line[2:] if line.startswith("22") else line for line in text.splitlines()) + "\n", lambda text: text + text.splitlines()[0] + "\n", lambda text: "\n".join("07" + line[2:] if line.startswith("06") else line for line in text.splitlines()) + "\n"])
def test_malformed_records_fail(mutation):
    with pytest.raises(ValueError):
        loads(mutation(dumps(next(generate_cases(1)))))


def test_output_worker_and_spaced_bic_are_parsed_without_losing_cents():
    primary = "001-23-4567 01/02/1950" + f"{Decimal('1234.50'):8.2f}{Decimal('1851.70'):8.2f}{Decimal('930'):8.2f}" + "  62 and  1 month  L T"
    member = "001-23-4567 02/03/1950" + f"{Decimal('1234.50'):8.2f}{Decimal('1851.70'):8.2f}{Decimal('617.20'):8.2f}{Decimal('432'):8.2f}" + " L B  T"
    result = parse_output(primary + "\n" + member + "\nNeed annual pre-1951 earnings in prior case\n")
    assert result["primary_insurance_amount"] == "1234.50"
    assert result["maximum_family_benefit"] == "1851.70"
    assert result["benefits"][0]["age_months"] == 1
    assert result["benefits"][1]["bic"] == "B "
    assert result["benefits"][1]["full_benefit"] == "617.20"
    assert result["insured_status"] == {"combined": True, "fully": None, "currently": None, "disability": None}
    assert result["messages"] == ["Need annual pre-1951 earnings in prior case"]
    with pytest.raises(ValueError, match="method"):
        parse_output(member.replace(" L B ", " A B ") + "\n")


def test_output_adjacent_large_money_fields_and_uninsured():
    line = "000-00-0001 12/03/1950" + "10000.0015000.00 9999.00" + "  70 and  0 months   F"
    result = parse_output(line + "\n")
    assert result["primary_insurance_amount"] == "10000.00"
    assert result["insured_status"]["combined"] is False
    assert result["benefits"][0]["method"] == " "
    with pytest.raises(ValueError, match="method"):
        parse_output(line.replace("   F", " A F") + "\n")


@pytest.mark.parametrize("months", ["12", "99"])
def test_output_rejects_impossible_worker_months(months):
    row = "000-00-0023 01/15/1930  134.20  201.50  134.00  71 and  0 months L T\n"
    assert parse_output(row)["benefits"][0]["age_months"] == 0
    with pytest.raises(ValueError, match="months"):
        parse_output(row.replace(" 0 months", f"{months} months"))


def test_sample_26_rejects_unknown_family_method():
    row = "000-00-0026 02/15/1990 1672.10 2926.20 1254.00  870.00 L C  T\n"
    assert parse_output(row)["benefits"][0]["method"] == "L"
    with pytest.raises(ValueError, match="method"):
        parse_output(row.replace(" L C ", " ? C "))


def test_output_wide_family_amounts_require_exact_padding():
    row = "000-00-0026 02/15/1990" + "125000.00200000.00105000.25101000.00" + " L C  T\n"
    member = parse_output(row)["benefits"][0]
    assert member["full_benefit"] == "105000.25"
    assert member["benefit"] == "101000.00"
    for bad in (" 101000.00", " 870.00", "   870.00", "  870.009", "  -12.50"):
        with pytest.raises(ValueError):
            parse_output(row.replace("101000.00", bad))


def test_output_signed_zero_is_zero():
    row = "000-00-0028 01/15/1942 2200.00   -0.00 2200.00  56 and  0 months S T\n"
    result = parse_output(row)
    assert result["maximum_family_benefit"] == result["benefits"][0]["maximum_family_benefit"] == "0.00"


def test_output_malformed_numeric_row_fails():
    with pytest.raises(ValueError, match="Could not parse calculator row"):
        parse_output("000-00-0001 12/03/1950 invalid result\n")


def test_codec_rejects_fields_that_cannot_survive_the_wire_format():
    with pytest.raises(ValueError, match="cessation amounts require"):
        DisabilityPeriod(date(2000, 1, 1), Month(2000, 6), Month(2000, 1), cessation_pia=Decimal(1))
    with pytest.raises(ValueError, match="BIC"):
        FamilyMember("B\n", date(1950, 1, 1), Month(2020, 1))
    values = to_dict(next(generate_cases(1)))
    values["extra_records"] = ["131", "130"]
    with pytest.raises(ValueError, match="unique"):
        from_dict(values)
    values["extra_records"] = []
    values["ssn"] = "١٢٣٤٥٦٧٨٩"
    with pytest.raises(ValueError, match="nine-digit"):
        from_dict(values)


def test_codec_rejects_unpaired_disability_or_surplus_earnings_rows():
    text = dumps(list(generate_cases(2))[1])
    text = "\n".join("10" + line[2:] if line.startswith("09") else line for line in text.splitlines()) + "\n"
    with pytest.raises(ValueError, match="requires record 09"):
        loads(text)
    rows = dumps(next(generate_cases(1))).splitlines() + ["29       1.00"]
    text = "\n".join(sorted(rows, key=lambda row: int(row[:2]))) + "\n"
    with pytest.raises(ValueError, match="entered year span"):
        loads(text)


def test_codec_rejects_order_that_changes_vendor_date_semantics():
    rows = dumps(next(generate_cases(1))).splitlines()
    rows.insert(1, "04012024")  # before 03: vendor 03 would overwrite this month
    with pytest.raises(ValueError, match="increasing"):
        loads("\n".join(rows) + "\n")


@pytest.mark.parametrize("returncode, expected", [(1, "refused"), (2, "refused"), (3, "crashed"), (-11, "crashed")])
def test_runner_distinguishes_ssa_errors_from_unexpected_exits(monkeypatch, tmp_path, returncode, expected):
    import subprocess
    import run_cases

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], returncode, "", "Calculator diagnostic\n")

    monkeypatch.setattr(run_cases.subprocess, "run", fake_run)
    result = run_cases.run_raw(dumps(next(generate_cases(1))), BINARY, tmp_path)
    assert result["status"] == expected
    assert result["returncode"] == returncode
    assert "Calculator diagnostic" in result["messages"]


@pytest.mark.parametrize("returncode, write_empty, status, exit_code", [
    (0, True, "inconsistent", 1),
    (0, False, "inconsistent", 1),
    (2, False, "refused", 0),
], ids=["empty-output", "missing-output", "ssa-refusal"])
def test_cli_requires_rows_on_success(monkeypatch, tmp_path, returncode, write_empty, status, exit_code):
    import subprocess
    import run_cases

    def fake_process(command, **kwargs):
        if write_empty:
            (kwargs["cwd"] / "output").touch()
        return subprocess.CompletedProcess(command, returncode, "", "")

    monkeypatch.setattr(run_cases.subprocess, "run", fake_process)
    output = tmp_path / "results.jsonl"
    code = run_cases.main(["--count", "1", "--binary", sys.executable,
                           "--work-dir", str(tmp_path), "--output", str(output)])
    result = json.loads(output.read_text())
    run_id = run_cases.current_run_id(tmp_path)
    run_cases.require_run(result, run_id)
    assert (result["status"], code) == (status, exit_code)
    assert result["returncode"] == returncode
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert run_cases.require_run(summary, run_id)[status] == 1


@pytest.mark.skipif(not BINARY.exists(), reason="Build source first")
def test_three_generated_case_types_reach_calculator(tmp_path):
    from run_cases import run_case
    for index, case in enumerate(generate_cases(3, 55)):
        result = run_case(case, BINARY, tmp_path / str(index))
        assert result["status"] == "ran", result
        assert check_beneficiaries(result, expected_beneficiaries(case)) == []
        assert result["expected_beneficiaries"] == expected_beneficiaries(case)


def test_earnings_rows_place_amounts_in_year_order():
    """Hand-written golden records: a year-order change in either direction fails."""
    case = Case("000000042", date(1960, 1, 1), "male", BenefitType.RETIREMENT, Month(2022, 1),
                {2000: Decimal("1.00"), 2001: Decimal("2.00"), 2002: Decimal("3.00")})
    assert dumps(case).splitlines()[3] == "22       1.00       2.00       3.00"
    golden = "01000000042001011960\n031012022\n0620002002\n22       1.00       2.00       3.00\n"
    assert loads(golden).earnings == {2000: Decimal("1.00"), 2001: Decimal("2.00"), 2002: Decimal("3.00")}


def test_projection_records_move_the_entered_span():
    case = Case("000000043", date(1965, 1, 15), "male", BenefitType.RETIREMENT, Month(2032, 1),
                {2008: Decimal("100.00"), 2009: Decimal("200.00")}, earnings_years=(1986, 2031),
                backward_projection=Projection(ProjectionType.AVERAGE_WAGE, Decimal("0"), 2008),
                forward_projection=Projection(ProjectionType.CONSTANT, Decimal("1.5"), 2009))
    assert dumps(case) == ("01000000043001151965\n031012032\n0619862031\n071  0.002008\n082  1.502009\n"
                           "22     100.00     200.00\n")
    assert loads(dumps(case)) == case and from_dict(to_dict(case)) == case
    with pytest.raises(ValueError, match="entered span"):
        replace(case, earnings={2007: Decimal(1)})
    with pytest.raises(ValueError, match="record 06's span"):
        replace(case, earnings_years=(2009, 2031))
    with pytest.raises(ValueError, match="canonical"):
        loads(dumps(case).replace("071  0.002008", "071 0.0002008"))


def test_survivor_record_03_matches_ssa_writer():
    survivor = next(case for case in generate_cases(3) if case.benefit_type == BenefitType.SURVIVOR)
    assert "032000000" in dumps(survivor).splitlines()
    for record in ("032", "032012020"):
        with pytest.raises(ValueError, match="survivor's record 03"):
            loads(dumps(survivor).replace("032000000", record))


def _current_disability_with_cessation():
    """The reviewer's probe: generated disability case 2 at seed 55, plus cessation fields."""
    di = list(generate_cases(3, 55))[1]
    return di, di.disability[0], dict(cessation=di.entitlement.add(1), cessation_pia="2000.50", cessation_mfb="3100.90")


def test_current_disability_cessation_fields_are_rejected():
    di, period, cessation = _current_disability_with_cessation()
    with pytest.raises(ValueError, match="current disability period"):
        replace(di, disability=(replace(period, **cessation),))
    with pytest.raises(ValueError, match="current disability period"):
        replace(di, disability=(replace(period, cessation=cessation["cessation"]),))
    # The reviewer's record 09: accepted before, now refused by the reader too.
    record_09 = next(line for line in dumps(di).splitlines() if line.startswith("09"))
    text = dumps(di).replace(record_09, "0906132010122010072010012011   2000.50   3100.90")
    assert "0906132010122010072010012011   2000.50   3100.90" in text
    with pytest.raises(ValueError, match="current disability period"):
        loads(text)
    values = to_dict(di)
    values["disability"][0].update(cessation="2011-01", cessation_pia="2000.50", cessation_mfb="3100.90")
    with pytest.raises(ValueError, match="current disability period"):
        from_dict(values)


def test_from_dict_rejects_unknown_and_missing_keys():
    ret = list(generate_cases(3, 55))[0]
    later = replace(ret, benefit_date=ret.entitlement.add(24))
    typo = to_dict(later)
    typo["benefit_data"] = typo.pop("benefit_date")  # the reviewer's March 2017 -> 2015 case
    with pytest.raises(ValueError, match="Unknown case key.*benefit_data"):
        from_dict(typo)
    values = to_dict(list(generate_cases(3, 55))[1])
    values["disability"][0]["wait"] = values["disability"][0].pop("waiting")
    with pytest.raises(ValueError, match="Unknown disability period key.*wait"):
        from_dict(values)
    values = to_dict(ret)
    values["family"] = [{"bic": "B ", "birthdate": "1950-01-01", "entitlement": "2015-03"}]
    with pytest.raises(ValueError, match="Unknown family member key.*birthdate"):
        from_dict(values)
    values = to_dict(ret)
    values["backward_projection"] = {"kind": "constant", "pct": "1.00", "year": 1990}
    with pytest.raises(ValueError, match="Unknown backward_projection key.*pct"):
        from_dict(values)
    values = to_dict(ret)
    del values["earnings"]
    with pytest.raises(ValueError, match="Missing case key.*earnings"):
        from_dict(values)
    assert from_dict(to_dict(later)) == later


# The reviewer's worker-and-spouse case and its stock output (seed 55, case 1).
SPOUSE_CASE_ROWS = ("000-00-0001 04/06/1952 2302.10 4030.00 1832.00  62 and 11 months L T\n",
                    "000-00-0001 04/06/1952 2302.10 4030.00 1151.00  858.00 L B  T\n")


def _spouse_case():
    ret = list(generate_cases(3, 55))[0]
    return replace(ret, family=(FamilyMember("B ", ret.birth_date, ret.entitlement),))


def test_from_dict_rejects_colliding_earnings_years():
    values = to_dict(next(generate_cases(1, 55)))
    assert values["earnings"]["1978"] == "55656.72"
    values["earnings"]["01978"] = "0.00"
    with pytest.raises(ValueError, match="earnings year"):
        from_dict(values)


def test_cli_rejects_repeated_earnings_key(monkeypatch, tmp_path):
    import run_cases

    raw = json.dumps(to_dict(next(generate_cases(1, 55))))
    inputs = tmp_path / "cases.jsonl"
    inputs.write_text(raw.replace('"1978": "55656.72"', '"1978": "55656.72", "1978": "0.00"'))
    monkeypatch.setattr(run_cases, "run_case", lambda *args: pytest.fail("Duplicate key reached SSA"))
    with pytest.raises(ValueError, match="Duplicate JSON key.*1978"):
        run_cases.main(["--input", str(inputs), "--binary", sys.executable, "--work-dir", str(tmp_path)])


@pytest.mark.parametrize("key", ["01978", " 1978", "+1978", "1_978", "１９７８", 1978])
def test_from_dict_requires_canonical_earnings_years(key):
    values = to_dict(next(generate_cases(1, 55)))
    values["earnings"] = {key: "10.00"}
    with pytest.raises(ValueError, match="earnings year"):
        from_dict(values)


@pytest.mark.parametrize("field", ["disability", "family", "extra_records"])
def test_from_dict_rejects_false_instead_of_array(field):
    values = to_dict(_spouse_case())
    values[field] = False
    with pytest.raises(ValueError, match=field):
        from_dict(values)


@pytest.mark.parametrize("bad", [False, 0, "", [], {}])
def test_from_dict_rejects_invalid_benefit_date(bad):
    values = to_dict(_spouse_case())
    values["benefit_date"] = bad
    with pytest.raises(ValueError):
        from_dict(values)


@pytest.mark.parametrize("field", ["death_date", "entitlement", "onset", "cessation"])
def test_from_dict_rejects_false_optional_dates(field):
    _, disability, survivor = generate_cases(3, 55)
    if field == "entitlement":
        values = to_dict(survivor)
        values[field] = False
    elif field == "cessation":
        values = to_dict(disability)
        values["disability"][0][field] = False
    elif field == "onset":
        values = to_dict(_spouse_case())
        values["family"][0][field] = False
    else:
        values = to_dict(_spouse_case())
        values[field] = False
    with pytest.raises(ValueError):
        from_dict(values)


@pytest.mark.parametrize("field", ["earnings", "cessation_pia", "cessation_mfb", "percent"])
@pytest.mark.parametrize("bad", [False, 0, 0.5])
def test_from_dict_requires_decimal_strings(field, bad):
    prior = DisabilityPeriod(date(2000, 2, 3), Month(2000, 8), Month(2000, 3), Month(2003, 3))
    values = to_dict(replace(_spouse_case(), disability=(prior,)))
    if field == "earnings":
        values["earnings"]["1978"] = bad
    elif field == "percent":
        values["forward_projection"] = {"kind": "constant", "year": values["earnings_years"][1],
                                        "percent": bad}
    else:
        values["disability"][0][field] = bad
    with pytest.raises(ValueError, match="decimal string"):
        from_dict(values)


def _run_with_output(monkeypatch, tmp_path, output: str) -> dict:
    import subprocess
    import run_cases

    def fake_process(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(output)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(run_cases.subprocess, "run", fake_process)
    return run_cases.run_case(_spouse_case(), BINARY, tmp_path)


@pytest.mark.parametrize("output, status", [
    ("".join(SPOUSE_CASE_ROWS), "ran"),
    (SPOUSE_CASE_ROWS[0][1:] + SPOUSE_CASE_ROWS[1], "crashed"),      # reviewer: truncated worker SSN
    (SPOUSE_CASE_ROWS[0], "inconsistent"),                          # reviewer: spouse row removed
    (SPOUSE_CASE_ROWS[1], "inconsistent"),                          # worker row removed
    ("".join(SPOUSE_CASE_ROWS) + SPOUSE_CASE_ROWS[1], "inconsistent"),  # unexpected extra row
    (SPOUSE_CASE_ROWS[1] + SPOUSE_CASE_ROWS[0], "inconsistent"),    # rows out of order
    (SPOUSE_CASE_ROWS[0] + SPOUSE_CASE_ROWS[1].replace(" B  T", " C1 T"), "inconsistent"),  # wrong BIC
    (SPOUSE_CASE_ROWS[0] + SPOUSE_CASE_ROWS[1].replace("2302.10", "2302.20"), "inconsistent"),  # PIA disagrees
    ("".join(SPOUSE_CASE_ROWS)[:-1], "crashed"),                    # unfinished last line
    (SPOUSE_CASE_ROWS[0] + "\n" + SPOUSE_CASE_ROWS[1], "crashed"),  # blank line among rows
    (SPOUSE_CASE_ROWS[0] + "Unexpected calculator note\n" + SPOUSE_CASE_ROWS[1], "crashed"),
    (SPOUSE_CASE_ROWS[0] + "Need annual pre-1951 earnings in prior case\n" + SPOUSE_CASE_ROWS[1], "crashed"),
    (SPOUSE_CASE_ROWS[0] + SPOUSE_CASE_ROWS[1].replace(" B  T", " B  F"), "inconsistent"),
    ("".join(SPOUSE_CASE_ROWS).replace("1832.00", "1832E+0"), "crashed"),
    ("".join(SPOUSE_CASE_ROWS).replace(" 858.00", "858.000"), "crashed"),
], ids=["stock", "truncated-worker-ssn", "spouse-row-removed", "worker-row-removed", "extra-row",
        "reordered", "wrong-bic", "pia-disagrees", "unfinished-line", "blank-line", "unknown-line",
        "message-between-rows", "insurance-disagrees", "exponent", "family-precision"])
def test_runner_reports_ran_only_for_complete_output(monkeypatch, tmp_path, output, status):
    result = _run_with_output(monkeypatch, tmp_path, output)
    assert result["status"] == status, result["messages"]


def test_output_parser_rejects_unknown_lines_and_misplaced_messages():
    with pytest.raises(ValueError, match="neither a benefit row nor a known calculator message"):
        parse_output(SPOUSE_CASE_ROWS[0][1:] + SPOUSE_CASE_ROWS[1])
    with pytest.raises(ValueError, match="does not follow a benefit row"):
        parse_output("Need annual pre-1951 earnings in prior case\n" + SPOUSE_CASE_ROWS[0])
    with pytest.raises(ValueError, match="mid-line"):
        parse_output(SPOUSE_CASE_ROWS[0].rstrip("\n"))
    parsed = parse_output("".join(SPOUSE_CASE_ROWS) + "Need annual pre-1951 earnings in prior case\n")
    assert parsed["messages"] == ["Need annual pre-1951 earnings in prior case"]
    assert check_beneficiaries(parsed, expected_beneficiaries(_spouse_case())) == []


def test_cli_failed_launch_clears_summary(monkeypatch, tmp_path):
    import run_cases

    summary = tmp_path / "summary.json"
    summary.write_text('{"ran": 1}')

    def interrupted(*args):
        raise RuntimeError("run interrupted")

    monkeypatch.setattr(run_cases, "run_case", interrupted)
    with pytest.raises(RuntimeError, match="run interrupted"):
        run_cases.main(["--count", "1", "--binary", sys.executable, "--work-dir", str(tmp_path)])
    assert not summary.exists()
