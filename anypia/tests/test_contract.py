"""Regression probes for the calculator contract, using the pinned cases."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from anypia import run_cases
from anypia.cases import expected_beneficiaries, from_dict, loads, loads_many, money
from anypia.tests import test_examples as examples


@pytest.mark.parametrize("supplied", [False, True])
@pytest.mark.parametrize("number, original, replacement", [
    *((8, "\n22", sep + "22") for sep in ("\r", "\v", "\f", "\x1c", "\x1d", "\x1e")),
    (8, "  200000.00", " 2_00000.00"),
    (6, "   1672.10", "  1_672.10"),
    (8, "  200000.00", "        2e5"),
    (8, "  200000.00", " 200000.000"),
    (8, "  200000.00", " 0200000.00"),
], ids=["cr", "vt", "ff", "fs", "gs", "rs", "earnings", "cessation", "exponent", "precision", "leading-zero"])
def test_raw_gate_before_launch(tmp_path, monkeypatch, number, original, replacement, supplied):
    text = examples.INPUTS[number]
    case = loads(text)
    expected = expected_beneficiaries(case) if supplied else None
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Reached SSA"))
    bad = text.replace(original, replacement, 1)
    assert bad != text
    with pytest.raises(ValueError):
        run_cases.run_raw(bad, examples.BINARY, tmp_path, expected=expected)
    with pytest.raises(ValueError):
        loads_many(text + bad)
    assert loads(text.replace("\n", "\r\n")) == case


@pytest.mark.parametrize("number, path", [
    (4, ("birth_date",)), (19, ("death_date",)), (9, ("family", 0, "birth_date")),
    (9, ("family", 0, "onset")), (15, ("disability", 1, "onset")),
])
def test_whole_dates(number, path):
    data = deepcopy(examples.TYPED[f"guide-{number}"])
    target = data
    for key in path[:-1]:
        target = target[key]
    for day in ("19600902", "1960-09-02", "1960W355", "1960-W35-5"):
        target[path[-1]] = day
        from_dict(data)
    for bad in ("1960090299", "19600902xy", "1960W35599", "19600902é"):
        target[path[-1]] = bad
        with pytest.raises(ValueError):
            from_dict(data)


@pytest.mark.parametrize("bad", ["2_00000.00", "2e5", "+200000.00"])
def test_whole_amounts(bad):
    for value in (bad, "200000.00x"):
        with pytest.raises(ValueError):
            from_dict({**examples.TYPED["guide-8"], "earnings": {"2012": value}})
    with pytest.raises(ValueError):
        money(bad)


@pytest.mark.parametrize("failure", ["binary", "count", "invalid-count", "json", "interrupt"])
def test_failed_cli_rerun(tmp_path, monkeypatch, failure):
    rows = tmp_path / "results.jsonl"
    summary = tmp_path / "summary.json"
    inputs = tmp_path / "cases.jsonl"
    inputs.write_text((json.dumps(examples.TYPED["guide-18"]) + "\n") * 2)
    args = ["--binary", sys.executable, "--work-dir", str(tmp_path), "--output", str(rows), "--input", str(inputs)]

    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(examples.KNOWN["18"]["output"])
        (kwargs["cwd"] / "details.out").write_text("report")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    assert run_cases.main(args) == 0
    previous = json.loads(summary.read_text())
    old_rows = rows.read_text().splitlines()
    assert len(old_rows) == previous["ran"] == 2
    invalid = tmp_path / "invalid"
    invalid.write_text('{"family":null}\n')
    if failure == "interrupt":
        run_case = run_cases.run_case

        def interrupt_before_second(case, binary, directory, *args):
            if directory.name == "case-000002":
                raise KeyboardInterrupt
            return run_case(case, binary, directory, *args)

        monkeypatch.setattr(run_cases, "run_case", interrupt_before_second)
    extra, error = {
        "binary": (["--binary", str(tmp_path / "missing")], SystemExit),
        "count": (["--count", "-1"], SystemExit),
        "invalid-count": (["--count", "bad"], SystemExit),
        "json": (["--input", str(invalid)], ValueError),
        "interrupt": ([], KeyboardInterrupt),
    }[failure]
    with pytest.raises(error):
        run_cases.main(args + extra)
    assert not summary.exists()
    assert not rows.exists() or not set(old_rows).intersection(rows.read_text().splitlines())
    assert (tmp_path / "run-id").is_file()
    current = run_cases.current_run_id(tmp_path)
    assert previous["run_id"] != current
    assert all(json.loads(line)["run_id"] == previous["run_id"] for line in old_rows)
    if failure == "interrupt":
        assert json.loads(rows.read_text())["run_id"] == current
    with pytest.raises(ValueError, match="run"):
        run_cases.read_artifact(tmp_path / "case-000002/details.out", current)


@pytest.mark.parametrize("consumer", ["summary", "pin"])
@pytest.mark.parametrize("stale", [None, "earlier"])
def test_readers_require_current_results(tmp_path, monkeypatch, consumer, stale):
    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(examples.KNOWN["18"]["output"])
        (kwargs["cwd"] / "details.out").write_text("report")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    original = run_cases.run_raw

    def other_run(*args, **kwargs):
        result = original(*args, **kwargs)
        if stale is None:
            result.pop("run_id", None)
        else:
            result["run_id"] = stale
        return result

    if consumer == "summary":
        monkeypatch.setattr(run_cases, "run_raw", other_run)
        with pytest.raises(ValueError, match="run"):
            run_cases.main(["--binary", sys.executable, "--count", "1", "--work-dir", str(tmp_path)])
        assert not (tmp_path / "summary.json").exists()
    else:
        monkeypatch.setattr(examples, "WORK", tmp_path / "examples")
        examples.WORK.mkdir()
        (examples.WORK / "run-id").write_text("a" * 32)
        monkeypatch.setattr(examples, "run_raw", other_run)
        with pytest.raises(ValueError, match="run"):
            examples.execute_example(18)
        assert not (examples.WORK / "sample-18/comparison.json").exists()


@pytest.mark.parametrize("bad_case", ["sample-02", "embedded-source-sample"])
@pytest.mark.parametrize("stale", [None, "earlier"])
def test_report_refuses_mixed_runs(tmp_path, monkeypatch, bad_case, stale):
    from anypia.tests import report_examples as report

    monkeypatch.setattr(report, "__file__", str(tmp_path / "tests/report_examples.py"))
    work = tmp_path / "work"
    root = work / "examples"
    root.mkdir(parents=True)
    (root / "run-id").write_text("a" * 32)
    for number in range(1, 32):
        directory = root / (f"sample-{number:02d}" if number <= 30 else "embedded-source-sample")
        directory.mkdir()
        data = dict(number=number, guide_pdf_page=65, status="ran", reproduced=True,
                    different={}, known_difference=False, run_id="a" * 32)
        if directory.name == bad_case:
            if stale is None:
                del data["run_id"]
            else:
                data["run_id"] = stale
        (directory / "comparison.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="run"):
        report.main()
    assert not (work / "example-results.json").exists()
    assert not (work / "example-results-table.md").exists()


@pytest.mark.parametrize("number", sorted(map(int, examples.KNOWN)))
@pytest.mark.parametrize("ending", ["\r", "\r\n"])
def test_pin_includes_line_endings(tmp_path, monkeypatch, number, ending):
    monkeypatch.setattr(examples, "WORK", tmp_path / "examples")
    examples.WORK.mkdir()
    (examples.WORK / "run-id").write_text("a" * 32)
    changed = examples.KNOWN[str(number)]["output"][:-1] + ending

    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_bytes(changed.encode("ascii"))
        (kwargs["cwd"] / "details.out").write_text("report")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    result = examples.execute_example(number)
    assert result["output"] == changed
    assert result["run_id"] == "a" * 32
    assert not result["known_difference"] and not result["reproduced"]


@pytest.mark.parametrize("ending", [b"\r", b"\r\n"])
def test_embedded_compares_bytes(tmp_path, monkeypatch, ending):
    monkeypatch.setattr(examples, "WORK", tmp_path / "examples")
    examples.WORK.mkdir()
    (examples.WORK / "run-id").write_text("a" * 32)
    monkeypatch.setattr(examples, "BINARY", Path(sys.executable))
    monkeypatch.setattr(examples, "SOURCE_BINARY", Path(sys.executable))
    row = b"000-00-0001 01/15/1940 1939.00 3394.10 1939.00  65 and  6 months L T"

    def replay(command, **kwargs):
        directory = kwargs["cwd"]
        suffix = ending if directory.name.endswith("-translated") else b"\n"
        (directory / "output").write_bytes(row + suffix)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    with pytest.raises(AssertionError):
        examples.test_embedded_source_example()
    result = json.loads((examples.WORK / "embedded-source-sample/comparison.json").read_text())
    assert result["run_id"] == "a" * 32
    assert not result["translated_output_identical"]


@pytest.mark.parametrize("age", [
    "2 and 0 month", "999999 and  1 month ", " 62 and  1 months", " 62 and  1 month",
    " 62 and 01 months", "006 and  1 month ",
])
def test_fixed_width_age(age):
    from anypia.cases import parse_output

    stock = examples.KNOWN["10"]["output"]
    original = " 62 and  1 month "
    for years in (101, 65535):
        valid = stock.replace(original, f"{years:3} and  1 month ")
        assert parse_output(valid)["benefits"][0]["age_years"] == years
    with pytest.raises(ValueError):
        parse_output(stock.replace(original, age))


@pytest.mark.parametrize("number, original, changed", [
    (4, " 5 T", " W T"), (26, " L C ", " W C "), (26, " L C ", " K C "),
], ids=["worker-W", "child-W", "children-K-L"])
def test_method_per_beneficiary(tmp_path, monkeypatch, number, original, changed):
    outputs = {
        4: "000-00-0004 09/02/1960  290.00  435.00  203.00  62 and  0 months 5 T\n",
        26: ("000-00-0026 02/15/1990 1672.10 2926.20 1254.00  870.00 L C  T\n" * 2
             + "000-00-0026 01/15/1950 1672.10 2926.20 1706.10  846.00 W W  T\n"),
    }
    output = outputs[number]

    def replay(command, **kwargs):
        (kwargs["cwd"] / "output").write_text(output)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", replay)
    assert run_cases.run_raw(examples.INPUTS[number], examples.BINARY, tmp_path)["status"] == "ran"
    output = output.replace(original, changed, 1)
    result = run_cases.run_raw(examples.INPUTS[number], examples.BINARY, tmp_path)
    assert result["status"] in {"crashed", "inconsistent"}
    assert "method" in " ".join(result["messages"])


@pytest.mark.parametrize("bad", ["15,,050.00", "150,50.00"])
def test_echo_requires_thousands_groups(bad):
    from anypia.tests import test_typed_examples as typed

    case = from_dict(examples.TYPED["guide-6"])
    details = ("R E G U L A R   E A R N I N G S\n"
               "86   2,412.00  88   7,132.00  90  16,125.00  92  18,275.00  94  19,350.00\n"
               "87   2,412.00  89  15,050.00  91  17,200.00  93  19,350.00  95  20,425.00\n")
    typed.assert_earnings_echo(case, typed.regular_earnings_table(details, case))
    with pytest.raises(AssertionError):
        typed.regular_earnings_table(details.replace("15,050.00", bad), case)


def test_sample_readers_preserve_record_endings(monkeypatch, tmp_path):
    """Neither fixture reader may repair malformed records ahead of the gate."""
    from anypia.tests import test_typed_examples as typed

    sample = examples.INPUTS[8][:-1]
    assert examples.split_examples(sample)[8] == sample
    monkeypatch.setattr(typed, "FIXTURES", tmp_path)
    (tmp_path / "batch-examples.pia").write_bytes(sample.encode("ascii"))
    (tmp_path / "embedded-source-sample.pia").write_bytes(b"01\r03\n")
    raw = typed.raw_examples()
    assert raw["guide-8"] == sample
    assert raw["embedded-source-sample"] == "01\r03\n"
