"""End-to-end checks on the evidence required for a family verdict."""

from copy import deepcopy
from dataclasses import replace
from datetime import date
from fractions import Fraction
from unittest.mock import patch

import pytest

import adapter
import evidence
import wage
from causes import explain
from faults import EARLY_COLA, planted
from people import Person, generate
from pinned import benefits, coverage, gross, recompute, run_cases


def label(row):
    return row["bucket"], row.get("cause")


def compare(person, family, directory):
    return explain(person, evidence.run(person, family, directory, "agreement"))


def example(family, index):
    return list(generate(family, index + 1, 20261216))[-1]


def multiyear():
    wages = [200, 200, 1000, 1040, 1160, 1240, 1360, 1480, 30000]
    return Person(
        date(1921, 1, 2), "male", dict(enumerate(wages, 1976)), date(1983, 10, 1), date(1985, 1, 1)
    )


def test_immutable_through_verdict(tmp_path):
    p = multiyear()
    insurance = wage.insurance

    def trim(person):
        if 1984 in person.earnings:
            del person.earnings[1984]
        return insurance(person)

    with (
        patch.object(wage, "insurance", trim),
        patch.object(evidence, "insurance", trim, create=True),
    ):
        assert label(compare(p, "recompute", tmp_path)) == ("open", None)
    assert p == multiyear()
    relative = example("insured", 85).relatives[0]
    earnings, relatives = dict(p.earnings), [relative]
    frozen = replace(p, earnings=earnings, relatives=relatives)
    earnings.clear()
    relatives.clear()
    assert frozen.earnings == p.earnings and frozen.relatives == (relative,)
    with pytest.raises(TypeError):
        del frozen.earnings[1984]
    with pytest.raises(AttributeError):
        frozen.relatives[0].relationship = "widow"
    row = evidence.run(p, "recompute", tmp_path, "fingerprint")
    object.__setattr__(p, "sex", "female")
    assert label(explain(p, row)) == ("open", None)


def test_future_earnings_at_first_january(tmp_path):
    p = multiyear()
    healthy = compare(p, "recompute", tmp_path)
    prefix = recompute._history_prefix
    with patch.object(recompute, "_history_prefix", lambda h, b, y: prefix(h, b, max(h))):
        row = compare(p, "recompute", tmp_path)
    assert row["ours"]["recomputed"] == row["ssa"]["pia"] == "113.70"
    assert label(row) == ("open", None)
    assert healthy["annual_ours"][1]["recomputed"] == "24.20"
    assert label(healthy) == ("disagreed", "transitional")
    assert row["annual_ours"][1]["recomputed"] == "109.90"
    assert row["annual_ssa"][1]["amounts"]["pia"] == "31.50"


def test_insurance_payments(tmp_path):
    p = example("insured", 85)
    parse = run_cases.parse_output

    def read(text):
        result = parse(text)
        for member in result["benefits"]:
            member["benefit"] = member["full_benefit"]
        return result

    with patch.object(run_cases, "parse_output", read):
        assert label(compare(p, "insured", tmp_path)) == ("open", None)
    row = compare(p, "insured", tmp_path)
    assert row["ours"] == row["ssa"]
    assert (row["ssa"]["0.full"], row["ssa"]["0.paid"]) == ("3.70", "3.00")
    assert label(compare(example("insured", 402), "insured", tmp_path)) == (
        "disagreed",
        "transitional",
    )


def test_yearly_credits_despite_same_flag(tmp_path):
    p = example("insured", 8)
    count = coverage._post1977_qc_count
    for fault in (
        patch.object(coverage, "_post1977_qc_count", lambda *a, **kw: min(3, count(*a, **kw))),
        patch.dict(wage.QC, {1990: 540}),
    ):
        with fault:
            row = compare(p, "insured", tmp_path)
        assert row["ours"] == row["ssa"] and row["ours"]["insured"]
        assert label(row) == ("open", None)
        assert "quarters" in row["checks"]["mismatches"]


def test_only_payable_survivors_share(tmp_path):
    p = example("survivor", 1966)
    row = compare(p, "survivor", tmp_path)
    assert label(row) == ("agreed", None)
    assert row["ours"]["0.paid"] == row["ssa"]["0.paid"] == "436.00"
    assert row["nonpayable"]["ours"]["1.paid"] == "416.00"
    assert row["payable_indices"] == [2, 3]
    row["full_family"]["exact"]["1.paid"] = "416.01"
    assert label(explain(p, row)) == ("open", None)
    with patch.object(evidence, "payable", lambda person: person):
        assert label(compare(p, "survivor", tmp_path)) == ("open", None)


def test_special_minimum_cannot_support_reindexing(tmp_path):
    # The program gives the widow the reindexed benefit above the special minimum
    # (ReindWid.cpp:76–90), so the rebuild does too. RS 00615.302 B.1 doesn't allow it.
    p = example("survivor", 371)
    healthy = compare(p, "survivor", tmp_path)
    assert set(healthy["methods"]) == {"C", "W"}
    aime = healthy["checks"]["observed_or_inferred"]["aime"]
    assert wage.award(p, aime)[1] == healthy["methods"]
    with planted("withhold reindexing above a special minimum"):
        assert "W" not in wage.award(p, aime)[1]
        planted_row = compare(p, "survivor", tmp_path)
    for row in (healthy, planted_row):
        assert label(row) == ("open", None)
        assert "RS 00615.302 B.1" in row["checks"]["mismatches"]["proof"]


def test_early_rounding_outside_scope(tmp_path):
    p = replace(multiyear(), birth=date(1920, 1, 2))
    assert adapter.eligibility(p) == 1982
    with pytest.raises(ValueError, match="1983"):
        wage.ordinary(p, 1982, 351)
    assert label(compare(p, "retired", tmp_path)) == ("open", None)


@pytest.mark.parametrize(
    ("family", "seed", "index", "cause"),
    [
        ("retired", 20261216, 70, None),
        ("retired_family", 20261216, 50, None),
        ("survivor", 20261216, 18, None),
        ("disabled", 20261216, 61, None),
        ("insured", 20261216, 51, None),
        ("retired", 0, 218, "special_minimum"),
        ("retired_family", 0, 162, "special_minimum"),
        ("survivor", 0, 47, "reindexed"),
        ("disabled", 0, 54, "special_minimum"),
        ("insured", 20261216, 402, "transitional"),
    ],
)
def test_complete_history(family, seed, index, cause, tmp_path):
    p = list(generate(family, index + 1, seed))[-1]
    row = compare(p, family, tmp_path)
    assert label(row) == ("disagreed" if cause else "agreed", cause)
    assert (row["ours"] == row["ssa"]) == (cause is None)
    missing = {"status": "crashed", "raw_output": "", "messages": []}
    with patch.object(evidence, "observe", return_value=(missing, True)):
        assert label(compare(p, family, tmp_path)) == ("open", None)
    for key in ("annual_ours", "annual_ssa"):
        incomplete = deepcopy(row)
        del incomplete[key][0]
        assert label(explain(p, incomplete)) == ("open", None)
    for day in [p.claim, date(p.claim.year + 1, 1, 1)]:
        if day >= p.benefit:
            continue

        def wrong(person, *args, day=day, **kwargs):
            amounts = adapter.calculate(person, *args, **kwargs)
            if person.benefit == day:
                key = "0.paid" if p.death else "worker"
                amounts[key] = adapter.dollars(Fraction(amounts[key]) + 1)
            return amounts

        with patch.object(evidence, "calculate", wrong):
            assert label(compare(p, family, tmp_path)) == ("open", None)


def test_complete_claim_credits(tmp_path):
    p = example("recompute", 1610)
    row = compare(p, "recompute", tmp_path)
    assert label(row) == ("agreed", None)
    claim = row["annual_ssa"][0]["amounts"]
    assert claim["insured"] and claim["worker"] == "691.00"
    assert claim["pia"] == row["annual_ours"][0]["pia"] == "686.10"
    assert row["quarters"][2001] == 4

    def drop(person):
        if person.benefit == p.claim:
            person = replace(person, earnings={y: a for y, a in p.earnings.items() if y < 2001})
        return adapter.ssa_case(person)

    with patch.object(evidence, "ssa_case", drop):
        assert label(compare(p, "recompute", tmp_path)) == ("open", None)


def test_complete_record_pia(tmp_path):
    state = gross.record_state

    def truncated(*args):
        record = state(*args)
        return replace(record, pia=Fraction(int(record.pia)))

    with patch.object(gross, "record_state", truncated):
        row = compare(example("disabled", 3), "disabled", tmp_path)
    assert label(row) == ("open", None)
    assert (row["ours"]["pia"], row["ssa"]["pia"]) == ("942.00", "942.40")


def test_complete_widows_with_stale_method(tmp_path):
    # A widow and two children whom the law allows the special minimum. The rebuild names
    # another method for the worker, and leaves every amount and every relative's method alone.
    p = list(generate("survivor", 218, 520317407))[-1]
    award = wage.award
    assert label(compare(p, "survivor", tmp_path)) == ("disagreed", "special_minimum+reindexed")

    def stale(*args):
        _, codes, amounts = award(*args)
        return "L", codes, amounts

    with patch.object(wage, "award", stale):
        row = compare(p, "survivor", tmp_path)
    assert (row["detail"]["method"], row["methods"]) == ("C", ["C", "C", "C"])
    assert label(row) == ("open", None)
    assert "SSA method at" in row["checks"]["mismatches"]["proof"]


def test_complete_payment_month(tmp_path):
    p = example("retired_family", 50)
    family = gross.family_benefits

    def at_claim(*args, **kwargs):
        kwargs["payment_month"] = adapter.month(p.claim)
        return family(*args, **kwargs)

    with patch.object(gross, "family_benefits", at_claim):
        row = compare(p, "retired_family", tmp_path)
    assert label(row) == ("open", None)
    assert row["exact"]["payment_month"] == str(p.claim) != str(p.benefit)


@pytest.mark.parametrize(
    ("family", "index", "field"),
    [("retired", 1, "_own_monthly_benefit_validated"), ("survivor", 0, "_reduce_and_offset")],
)
def test_complete_exact_payments(tmp_path, family, index, field):
    original = getattr(gross, field)

    def truncated(*args, **kwargs):
        a, b = original(*args, **kwargs)
        return a if family == "retired" else Fraction(int(a)), Fraction(int(b))

    with patch.object(gross, field, truncated):
        row = compare(example(family, index), family, tmp_path)
    assert row["ours"] == row["ssa"]
    assert label(row) == ("open", None)


def host(family, index):
    return list(generate(family, index + 1, 126838300))[-1]


@pytest.mark.parametrize("index", [778, 1131])
def test_complete_indexed_penny(tmp_path, index):
    p = host("survivor", index)
    row = compare(p, "survivor", tmp_path)
    assert label(row) == ("agreed", None)
    assert row["checks"]["indexed_penny"]
    assert row["ssa"] == row["ours"]
    indexed = benefits.indexed_history

    def other_cent(*args, **kwargs):
        values = indexed(*args, **kwargs)
        values[max(values)] += 0.01
        return values

    with patch.object(benefits, "indexed_history", other_cent):
        assert label(compare(p, "survivor", tmp_path)) == ("open", None)


def test_complete_threshold_conflict(tmp_path):
    p = host("recompute", 1334)
    healthy = compare(p, "recompute", tmp_path)
    assert label(healthy) == ("agreed", None)
    assert healthy["annual_ours"][1]["increase"] == "1.00"
    with planted(EARLY_COLA):
        row = compare(p, "recompute", tmp_path)
    assert label(row) == ("open", None)
    assert row["annual_ours"][1]["increase"] == "0.90"
    assert "rebuild" in row["checks"]["mismatches"]["proof"]


def test_complete_minimum_and_w(tmp_path):
    row = compare(host("survivor", 1566), "survivor", tmp_path)
    assert label(row) == ("open", None)
    assert set(row["methods"]) == {"C", "W"}
    assert "00615.302" in row["checks"]["mismatches"]["proof"]
    assert row["annual_ssa"][0]["amounts"]["pia"] == "600.90"


def test_complete_stale_cause(tmp_path):
    p = example("retired", 1)
    row = compare(p, "retired", tmp_path)
    assert label(row) == ("agreed", None)
    row.update(bucket="refused_ours", refusal="unsupported", cause="special_minimum")
    assert label(explain(p, row)) == ("refused_ours", None)


def test_complete_limits(tmp_path):
    row = compare(multiyear(), "recompute", tmp_path)
    assert label(row) == ("disagreed", "transitional")
    limits = " ".join(row["limits"])
    assert "borrows" not in limits
    assert "combined insured flag" in limits and "quarter counts are unchecked" in limits
    assert "no worker payment or family maximum" in limits
