ANYPIA: BUILT

Pinned **8 artifact bodies** (6 SSA files, Boost source, Boost checksum metadata), plus **6 Wayback availability responses**: **14 rows in SOURCES.tsv**. All 14 were downloaded again through `fetch.sh` and their sizes and SHA-256 hashes verified.

Coverage: **39 computed / 3 not computed / 3 input only** (45 rows). **Family maximum: computed and applied. Insured status: fully/currently/disability computed internally; stock output exposes combined eligibility only. Earnings test: not applied by the batch path** (inferred from source path inspection). GPO and widow(er)'s RIB-LIM are also absent from the calculation path (source-inspection inferences).

Examples: **23 of 30 documented guide cases reproduce every field the guide gives; 7 differ**, and `tests/fixtures/known-differences.json` pins their exact values. All **31 distinct examples ran** (30 guide cases plus SSA's separate embedded source sample) with every expected beneficiary row: **0 refused, 0 inconsistent, 0 crashed**. The embedded sample has no documented numeric baseline. **We have not established a cause of the seven differences.** The pinned source's base year is 2025 and the guide's is 2026, but changing record 40's year to 2025 leaves five of the seven unchanged, and that field does not set the compiled base year (Task 5).

Generated cases: **1,000 attempted; 1,000 ran; 0 refused; 0 inconsistent; 0 crashed**, seed 0, under the runner that checks every output row against the typed inputs (`work/generated-r1/summary.json`). Composition: 334 retirement, 333 disability, 333 survivor families; all **1,853 benefit rows** match the expected beneficiaries.

Patch: **`patches/0001-console-resource-strings.patch`** — replace MFC-only string formatting required to link the stock DETAILS report, using SSA's resource strings. **Zero calculation lines changed.** Original vendor files remain intact.

Downloads, vendor sources, build products and run evidence stay in their ignored directories.

## Task 1 — Fetch and pin

Completed. Pinned five SSA artifacts: source page (`20260831011110`), batch page (`20260831011110`), calculation ZIP (`20250902042939`), interface/console source ZIP (`20250902043021`), and guide (`20260824100959`). `SOURCES.tsv` also records availability-API responses and Boost release metadata. Downloads are treated as untrusted data; no supplied executable is run. Safe ZIP extraction succeeded; traversal, symlinks, and source expansion over 200 MB are rejected. `fetch.sh` repeats downloads and verifies byte counts and SHA-256; `--verify` checks local pins.

## Task 2 — Licence

Completed. `LICENCE-NOTES.md` quotes the guide's copyright/distribution statement, PDF page 3, with snapshot and digest. SSA Actuarial Services is acknowledged.

## Task 3 — Coverage

Completed: `COVERAGE.md` has 45 rows: **39 computed, 3 not computed, 3 input only**, with file-and-line evidence read from the source. Family maximums are computed and applied. Fully/currently/disability insured statuses are computed internally; stock batch output exposes only combined eligibility. Retirement earnings test and widow(er)'s limit have no call in the batch calculation path. Government pension offset is not implemented in that path. These are source-read findings, not results inferred from class names.

## Task 4 — Build

Completed using Apple clang 21.0.0, C++14, and the stock `ANYPIAB`, `ONEBIGFILE`, `DETAILS` macros. Compiled and linked **231/231 translation units** into `work/build/anypiab`; `work/build.log` ends `EXIT_CODE=0`. Before fetching Boost, the includes were read: date/time Gregorian/local time and serialization access/base_object. Boost 1.81.0 archive size **118,797,750 bytes** was obtained by HEAD and announced before download; the published SHA-256 matched. Extracted only a conservative transitive header closure (including macro-selected configuration/preprocessor/MPL headers): **1,767 headers, 17,153,416 bytes**, below the 200 MB cap. No Boost tool or bundled executable is run.

Patch: `patches/0001-console-resource-strings.patch` replaces MFC-only string formatting needed to link the stock DETAILS report. Its lookup is generated from SSA's original resource strings. It affects one interface source file in `work/ported/`, leaving `vendor/` untouched and changing **zero calculation lines**. The other port choices are build configuration: existing standard-bitset Windows support files without defining WIN32, and correct source include directories. No calculation patch or algorithm substitution was needed.

## Task 5 — SSA examples

Completed. We read all 30 sample cases from the pinned SSA `.pia` input archive and transcribed all 30 documented numerical baselines from the guide (PDF pages 65–75), independently of the build. Tests retain the expected amounts instead of replacing them with calculator output. All 30 ran with every expected beneficiary row. **23 reproduce every documented field; 7 differ.** The pinned source declares base year 2025 (`vendor/oactobjs32/include/BaseYearNonFile.h:30,36`) and the guide computes at 2026, but no test links that gap to any of the seven differences.

Changing only record 40's first field from 2026 to 2025 leaves SSA's output unchanged for samples 1, 2, 5, 8 and 18, and for control sample 6. Samples 10 and 21 change and still differ from the guide: sample 10's PIA moves from $1,492.30 to $1,594.30 (guide $1,562.90), and sample 21's from $3,714.00 to $3,806.50 (guide $3,826.10). The source shows why this test cannot settle the question. `parseAssump` reads that field into `istart2` and only range-checks it (`piadata/piaread.cpp:756–757`, `piadata/UserAssumptions.cpp:174–180`); `istart2` then sets the first year of the user-entered assumption series in records 41–44, 56–59 and 61–68 (`piadata/piaread.cpp:649–650`, `:706–707`, `:774–776`, `:796–798`). Only samples 10 and 21 carry those records (41 and 56). The compiled `BaseYearNonFile::YEAR` does not come from the input.

The separate embedded sample is run directly by compiling SSA's stock `main` without `ANYPIAB`, then compared to its exact batch-record translation. Both ran and agreed: PIA $1,939.00, MFB $3,394.10, worker benefit $1,939.00. There is no documented numeric baseline for that sample, so it is counted as execution, not independent reproduction.

The table below records all guide comparisons. In sample 22 the child-care method sets the PIA, and the detailed report prints the guide's regular PIA, $1,468.00, on its `Wage-Indexed Formula Non-Freeze (1977 Act) PIA` line (`piaout/OnePage.cpp:145–184`). Taking that line for the regular PIA is our reading; with it, sample 22 reproduces all three of the guide's fields. Each differing example xfails only if the guide comparisons and the complete text of SSA's `output` file both match the pins. This includes fields such as sample 1's MFB that the guide omits. The tests check selected fields in `details.out` separately. None of the seven xfails counts as a pass. `work/examples/` and `work/example-results.json` hold the observed and expected fields and the calculator messages.

| Guide sample | Result | Differences |
|---|---|---|
| 1 (PDF p. 65) | Documented output differs (pinned) | PIA: expected 4968.50, observed 4982.40; MBA: expected 4968.00, observed 4982.00 |
| 2 (PDF p. 65) | Documented output differs (pinned) | PIA: expected 4254.20, observed 4063.30; MBA: expected 4254.00, observed 4063.00 |
| 3 (PDF p. 65) | All documented fields reproduced | — |
| 4 (PDF p. 66) | All documented fields reproduced | — |
| 5 (PDF p. 66) | Documented output differs (pinned) | regular PIA: expected 441.70, observed 440.40; re-indexed widow(er) guarantee PIA: expected 477.20, observed 478.20 |
| 6 (PDF p. 66) | All documented fields reproduced | — |
| 7 (PDF p. 67) | All documented fields reproduced | — |
| 8 (PDF p. 67) | Documented output differs (pinned) | PIA: expected 12782.50, observed 12474.60; MBA: expected 12782.00, observed 12474.00 |
| 9 (PDF p. 67) | All documented fields reproduced | — |
| 10 (PDF p. 68) | Documented output differs (pinned) | PIA: expected 1562.90, observed 1492.30; MBA: expected 1100.00, observed 1050.00 |
| 11 (PDF p. 68) | All documented fields reproduced | — |
| 12 (PDF p. 68) | All documented fields reproduced | — |
| 13 (PDF p. 69) | All documented fields reproduced | — |
| 14 (PDF p. 69) | All documented fields reproduced | — |
| 15 (PDF p. 69) | All documented fields reproduced | — |
| 16 (PDF p. 70) | All documented fields reproduced | — |
| 17 (PDF p. 70) | All documented fields reproduced | — |
| 18 (PDF p. 70) | Documented output differs (pinned) | PIA: expected 3478.50, observed 3383.80; MBA: expected 4313.00, observed 4195.00 |
| 19 (PDF p. 71) | All documented fields reproduced | — |
| 20 (PDF p. 71) | All documented fields reproduced | — |
| 21 (PDF p. 72) | Documented output differs (pinned) | PIA: expected 3826.10, observed 3714.00; MBA: expected 3826.00, observed 3714.00 |
| 22 (PDF p. 72) | All documented fields reproduced | — |
| 23 (PDF p. 72) | All documented fields reproduced | — |
| 24 (PDF p. 73) | All documented fields reproduced | — |
| 25 (PDF p. 73) | All documented fields reproduced | — |
| 26 (PDF p. 73) | All documented fields reproduced | — |
| 27 (PDF p. 74) | All documented fields reproduced | — |
| 28 (PDF p. 74) | All documented fields reproduced | — |
| 29 (PDF p. 74) | All documented fields reproduced | — |
| 30 (PDF p. 75) | All documented fields reproduced | — |


## Additional sample data provenance

The source archives lack the `.pia`/`.dat` sample files promised by the source page. Pinned the batch page's `anypiabz.zip` (`20260824101400`), 318,507 bytes, and extracted **only** `anypiab.pia` into `vendor/samples/`; the supplied executable stays inside the archive and is never run. `SOURCES.tsv` now contains 14 downloaded response rows: six SSA artifacts, six availability-API responses, Boost release checksum metadata, and the Boost source archive. The guide computes examples at 2026; the pinned source's base year is 2025. Comparison must retain this version gap.

## Task 6 — Input/output adapter

Completed. `FORMAT.md` describes the batch launch contract, fixed-width records, source lines, output fields, and supported subset. `cases.py` is standard library only: typed exact-cent earnings, birth/sex, entitlement/benefit dates, disability onset/waiting/cessation, death, and family members; single/batch serializers and parsers; typed JSON conversion; output parsing; and a seeded family generator. The typed subset also covers projection records 07/08, an entered earnings span wider than the entered amounts, and cases without earnings rows. Each of the 31 example inputs has a typed equivalent in `tests/fixtures/typed-examples.json` that writes SSA's records byte for byte. `from_dict` rejects unknown and missing keys, and `Case` rejects cessation fields on a current disability period, which SSA's reader skips. Granular insurance components remain JSON null because stock output does not expose them; combined eligibility is retained.

Hypothesis round-trip properties and edge regressions pass, including decimal widths, paired disability records, record ordering, extra-record preservation, family indexing, and malformed output. Live integration passes. All 124 documentation source references were checked for existing files, and the format reference ranges were corrected after review. `work/cases-live-tests.log` records 14 passing tests before the final classification regressions; `work/cases-classification-tests.log` records **18 passed**, `EXIT_CODE=0`. SSA exit codes 1 and 2 count as refused; signals, unexpected exit codes, timeouts and parser failures count as crashed. The parser requires fixed-point benefit amounts with two decimals and a minimum width of eight. SSA's one known message can appear only once after all rows. See FORMAT.md for the source references.

## Task 7 — Runner and generated cases

Completed. `run_cases.py` clears `output` and `details.out`, writes one input and executes the locally built binary in each isolated case directory. It keeps the new calculator output, stdout, stderr and messages. It emits one JSON line per case with the inputs, PIA, MFB, each benefit, and available insurance results. It reports one of four statuses. `ran` means the output holds exactly the beneficiary rows the typed inputs imply, with one PIA, MFB and combined insurance flag. `refused` covers SSA's exit codes 1 and 2. `inconsistent` covers exit 0 with empty or missing output, a missing, extra, reordered or relabelled row, or rows that disagree on PIA, MFB or insurance. `crashed` covers signals, timeouts and output the parser rejects. Uninsured results still count as runs, and the runner exits nonzero when any case crashed or is inconsistent. Six review checks exercised normal, refused, empty-output, signal, malformed-output and timeout paths.

The four-status runner reran the same 1,000 cases (`work/generated-r1.log`, which ends `EXIT_CODE=0`). The prescribed `uv run` could not resolve pytest offline from the workspace cache (see Earlier verification), so the rerun used that cache's environment interpreter:

```sh
anypia/work/uv-cache/environments-v2/c8e260da98483292/27266a99771571d6/bin/python \
  anypia/run_cases.py --count 1000 --seed 0 \
  --work-dir anypia/work/generated-r1 --output anypia/work/generated-r1.jsonl
```

| Family kind | Attempted | Ran | Refused | Inconsistent | Crashed |
|---|---:|---:|---:|---:|---:|
| Retired worker | 334 | 334 | 0 | 0 | 0 |
| Disabled worker | 333 | 333 | 0 | 0 | 0 |
| Survivor | 333 | 333 | 0 | 0 | 0 |
| Total | 1,000 | 1,000 | 0 | 0 | 0 |

Each case's stock output is byte-identical to the first run's (`work/generated.jsonl`, from `uv run --with pytest --with hypothesis anypia/run_cases.py --count 1000 --seed 0 --output anypia/work/generated.jsonl`), although survivor cases now send record 03 as `032000000`, as SSA's own writer does. `work/generated-r1/summary.json` and `work/generated-r1.jsonl` hold the rerun's results. The runner now checks every row against the typed inputs itself; for the first run, a separate audit checked the same 1,853 rows, their identifiers, PIA/MFB availability and combined insured flags (`work/generated-audit.log`, `EXIT_CODE=0`). These ordinary families use historical dates to avoid forecast assumptions; acceptance is measured, and this run does not establish coverage of all historical/statutory branches.

## Round 2 verification

The one-worker suite went from **223 passed, 7 xfailed** at `b609bb3` to
**264 passed, 7 xfailed** with no failures or skips. Both runs exited 0
(`work/fix-r2/baseline.log` and `work/fix-r2/suite-final.log`). Disabling the
cache provider gives one warning about the `cache_dir` setting on both runs.

The JSONL reader now rejects repeated keys. The adapter rejects malformed
dates, non-string amounts and percentages, noncanonical earnings keys and
invalid array types. An exit of 0 without rows fails the CLI. The guide and
earnings checks require fresh reports. All 432 entered post-1950 amounts match
the lesser of the input and the year's taxable maximum. The 75 annual maxima
match `vendor/oactobjs32/piadata/awbidtnf.cpp:48–68`. Only sample 8 in 2012 and
sample 16 in 1963 and 1968 exceed those maxima.

The scratch probes caught every round-two fault and the six round-one
mutations. `work/fix-r2/RESULTS.md` lists the tests and results. The seven
guide differences remain unexplained.

## Earlier verification

Round 1 ended with **223 passed, 7 xfailed** (`work/fix-r1/suite-final.log`).
Before round 1 the suite gave 41 passed, 8 xfailed and 1 failed. `test_seed_reproduces_three_family_types` exceeded Hypothesis's 200 ms deadline on its first, uncached call (`work/fix-r1/baseline-suite.log`). That test now sets `deadline=None`.

During round 1 the prescribed offline command failed in this workspace. `uv run --offline` reports that pytest is not in the cache (`work/fix-r1/uv-final-attempt.log`); an earlier attempt pinned to `pytest==9.2.0` and `hypothesis==6.170.15` failed the same way. We infer, without confirming it, that uv 0.12.13 cannot read the index that uv 0.11.7 wrote into `work/uv-cache`. Both review rounds used that cache's own environment (Python 3.15.2, pytest 9.2.0, Hypothesis 6.170.15) and ran the suite from the repository root with the same arguments.

```sh
UV_CACHE_DIR="$PWD/anypia/work/uv-cache" \
  anypia/work/uv-cache/environments-v2/c8e260da98483292/27266a99771571d6/bin/python \
  -m pytest anypia/tests -p no:cacheprovider -q
```

`work/fix-r1/RESULTS.md` records each mutation of the adapter, runner and parser that the suite catches, with the failing tests.

The full pinned fetch was repeated successfully (`work/fetch.log`, `EXIT_CODE=0`); local verification logs are separate (`work/fetch-verify.log`). The final build and native source sample link succeeded (`work/build.log`, `EXIT_CODE=0`). Audited all **588 original vendor source files** against the two pinned ZIP archives: every byte remains unchanged (`work/vendor-audit.log`, `EXIT_CODE=0`). Build logs retain inherited capitalization warnings in SSA include paths on this host; they did not prevent compilation/linking. No supplied binary was executed, no calculation source was patched, and all retained task files are under `anypia/`.
