# SSA Detailed Calculator console experiment

This builds SSA's public Detailed Calculator source with Apple clang, without
its graphical interface. Credit: **Social Security Administration, Actuarial
Services**; see [LICENCE-NOTES.md](LICENCE-NOTES.md).

[CONTRACT.md](CONTRACT.md) defines the supported inputs and what a result proves.
[PROGRESS.md](PROGRESS.md) records the measured results and example differences.
[COVERAGE.md](COVERAGE.md) maps source arithmetic to batch outputs, including
rules the batch path does not apply. Successful execution does not certify all
statutory rules or historical branches.

## What the tests establish

The open-source dynamic microsimulation model will compare its Social Security
benefit code with this build case by case, so the tests check what reaches SSA
and what comes back. The typed adapter in `cases.py` encodes each of SSA's 31
example inputs to SSA's own record text byte for byte, and SSA returns the same
output for the typed case as for the raw text. The tests check 432 entered
post-1950 earnings amounts against fresh reports, applying SSA's annual taxable
maximum to each amount. The adapter rejects misspelled or repeated JSON keys,
invalid dates, amounts of the wrong type, noncanonical earnings years and
cessation fields that SSA's reader would skip.

The runner clears `output` and `details.out` before each run. A case can be `ran`
only with one row per beneficiary, in order, and a consistent PIA, MFB and
insurance flag. If SSA exits 0 without rows, the runner reports `inconsistent`
and the CLI exits 1. SSA exits 1 and 2 still mean `refused`.

The build reproduces every documented field in 23 of the guide's 30 examples.
Samples 1, 2, 5, 8, 10, 18 and 21 differ from the guide. An expected failure
requires both the pinned guide comparisons and every byte of SSA's
`output` file, including line endings and the MFB when the guide omits it.
The tests check selected fields in `details.out` separately. We have not
found the cause of the differences.
The source's compiled base year and Trustees Report year, 2025, trail the
guide's computation year, 2026. Changing only record 40's year to 2025 leaves the
output of samples 1, 2, 5, 8 and 18 unchanged, but that field does not set the
base year ([tests/fixtures/README.md](tests/fixtures/README.md)).

The repository README counts a rule as covered when the calculator's source
computes it and our build reproduces every example SSA documents for it.
COVERAGE.md establishes the first condition only. We have not yet mapped its rows
to the guide examples that exercise each rule, so these results do not yet meet
the coverage standard for any rule. All seven differing examples set assumptions
for benefit increases or average wages, as the reproduced sample 6 also does.
They also exercise the re-indexed widow(er) guarantee (5), totalization (10),
earnings projection (18 and 21) and a current disability benefit (21).

## Running it

Run from the repository root on macOS:

```sh
./anypia/fetch.sh
./anypia/build.sh
UV_CACHE_DIR="$PWD/anypia/work/uv-cache" uv run --with pytest --with hypothesis \
  pytest anypia/tests
UV_CACHE_DIR="$PWD/anypia/work/uv-cache" uv run --with pytest --with hypothesis \
  anypia/run_cases.py --count 1000 --seed 0 --output anypia/work/generated.jsonl
```

Redirect long test/runner invocations to `anypia/work/` logs and append their
exit codes, as in the commands recorded in PROGRESS.md. Fetch/build scripts
already log themselves there. `fetch.sh --verify` checks existing pinned
downloads. `build.sh` safely unpacks sources and only the required Boost header
closure, applies the recorded report-formatting patch in `work/ported/`, and
builds `work/build/anypiab` plus SSA's embedded sample `work/build/anypiatest`.
Builds use at most four compiler workers; tests use one worker.

The Boost archive is 118,797,750 bytes; the extracted header closure is
17,153,416 bytes, below the enforced 200 MB extraction limit. Source ZIP
expansion also has a 200 MB cap. Downloaded archives are untrusted data; the
supplied Windows executable in the sample archive is never extracted or run.
Only executables compiled locally from source are executed.

`SOURCES.tsv` pins all 14 response bodies, including Wayback discovery metadata,
six SSA artifacts, Boost checksum metadata, and Boost source. Discovery metadata
can change when Wayback gains a snapshot: the script deliberately fails hash
verification rather than accepting changed bytes. Review any changed pin before
updating it. Downloaded gzip entities are retained byte-for-byte; derived PDF
and HTML are decoded locally.

`downloads/`, `vendor/`, and `work/` are ignored by git. Published fixtures retain
SSA's sample data and guide amounts independently of observed runs. The codec
and runner use Python's standard library. Tests additionally require pytest and
Hypothesis, provided through the requested `uv run` invocation. See
[FORMAT.md](FORMAT.md) for typed JSON inputs, fixed-width records, outputs and
the records the typed subset passes through unchanged.
