# Batch case format and JSON adapter

This describes the pinned source, read directly, rather than a guessed input format.
Paths below are relative to `anypia/`; downloads/vendor directories are intentionally
ignored by git and are recreated by `fetch.sh` and `build.sh`.

## Launch contract

The build defines `ANYPIAB` and `ONEBIGFILE`. In a working directory containing
`case.pia`, send `case\n` on stdin. The program changes the supplied extension to
`.pia`, reads records until another record `01` or EOF, and writes `output` in the
working directory. With `DETAILS`, SSA also writes `details.out` for non-Statement
cases (`vendor/anypiab/anypiabdoc.cpp:140–157,220–227`). The runner removes both
files before each launch. SSA reads the file stem into an 80-character buffer,
so use a short local stem. Source: `vendor/anypiab/anypiabdoc.cpp:137–175` and
`:188–245`. No arguments carry case values. Without `ONEBIGFILE` the alternate
source configuration accepts a list of file stems; the Python runner works with
both configurations by isolating one case per process.

Normal return code is 0; 1 stops processing (for example an input-open error); 2
means the program caught a case read/calculation error. These are not signal
codes. Our runner, not SSA, assigns four statuses:

| Status | When |
| --- | --- |
| **ran** | Exit 0, and the benefit rows match the input's beneficiaries exactly |
| **refused** | SSA exit 1 or 2 |
| **inconsistent** | Exit 0 with missing or empty output, a missing, extra or misplaced row, a different role, BIC, birth date or SSN, or rows that disagree on PIA, MFB or combined insurance |
| **crashed** | Any other exit, a signal, a timeout, or an output line the parser cannot read |

The input's beneficiaries are the rows `savecase()` writes for it
(`vendor/anypiab/anypiabdoc.cpp:283–329`): one worker row unless the case is a
survivor family, then one row per family record, in input order.
`cases.expected_beneficiaries` derives them from a typed case. `run_cases.py`
exits nonzero when any case crashed or came back inconsistent. JSON results and
per-case work directories keep the full stdout, stderr and output.

An uninsured `F` result counts as ran unless SSA prints `nan`. SSA divides by the
family's total benefit when it applies the family maximum
(`vendor/oactobjs32/include/piacal.h:205–207,219–221`). When the worker's PIA and
that total are both zero, SSA exits 0 and prints `nan` as the benefit of each
family member who counts toward the maximum. The harness reports the case as
crashed and names the line. SSA leaves a member whose BIC ends in 6 out of the
maximum (`include/bic.h:100`), so a family of only such members still runs.

Each CLI or example-suite run writes a fresh `run-id` in its work directory
(`work/examples` for the suite). Compare the `run_id` on every JSON result,
comparison and summary with that marker. The Markdown report includes the
same ID in a comment. A missing or different ID invalidates the evidence.
SSA files have a `run-id` beside them so their contents stay unchanged.
An interrupted CLI stream can contain partial results. Only a matching
`summary.json` establishes completion. The example reporter requires all
31 comparisons from one run.

## Records

Each line starts with a two-column decimal record number, conventionally zero
padded. There is no separating delimiter; spaces inside fields are significant.
Default earnings fields are 11 columns (`vendor/oactobjs32/piadata/piaread.cpp:28`).
The first record must be `01`. Blank lines terminate a case, so the typed adapter
rejects them. A following `01` starts another case. Source: `piaread.cpp:58–126`.
The wire format uses `MMDDYYYY` for full dates and `MMYYYY` for month/year
(`vendor/oactobjs32/misc/DateFormatter.cpp:75–78,187,193–196`).
`dumps` ends each record with a line feed (LF). SSA checks EOF immediately
after reading a line and can skip an unterminated last record
(`piaread.cpp:83–85`). Under [the contract](CONTRACT.md#3-before-launch),
`loads`, `loads_many` and `run_raw` require the typed serialization byte for
byte after converting CRLF to LF. No final LF is added. Other separators,
alternative numeric spellings and padding changes in typed fields fail with
`ValueError` before launch, even with explicit `expected`. SSA receives LF.

Positions below are **one-based within the payload after the two-digit record
number**, inclusive. The adapter supports the following records as typed fields.

| Record | Payload positions and meaning | Source evidence |
| --- | --- | --- |
| 01 | 1–9 synthetic SSN identifier, 10 sex (`0` male, `1` female), 11–18 birth `MMDDYYYY` | `piaread.cpp:316–325`; `include/Sex.h:16–19` |
| 02 | 1–8 worker death `MMDDYYYY`; legacy six-column death months exist but the adapter uses full dates | `piaread.cpp:345–362` |
| 03 | 1 benefit type (`1` retired worker, `2` survivor family, `3` disabled worker); 2–7 entitlement `MMYYYY` for a living worker. SSA's reader skips 2–7 for a survivor and its writer puts `000000` there, so the adapter writes and requires `2000000` | `piaread.cpp:375–385`; `piawrite.cpp:112–119`; `include/WorkerDataGeneral.h:47–53` |
| 04 | 1–6 month for which benefits are calculated (`MMYYYY`). Sets recalculation flag. Required for survivors. Otherwise omission uses initial entitlement month | `piaread.cpp:370–402` |
| 06 | 1–4 first earnings year, 5–8 last earnings year (`Case.earnings_years`) | `piaread.cpp:419–427` |
| 07, 08 | Backward (07) and forward (08) earnings projection: 1 type (`1` average-wage, `2` constant percent), 2–7 percent in `%6.2f` form, 8–11 the first (07) or last (08) year of entered earnings. For SSA's type `0`, no projection, the adapter omits the record, as SSA's writer does (`Case.backward_projection`, `Case.forward_projection`) | `piadata/piareadAny.cpp:111–150`; `piadata/piawriteAny.cpp:58–81`; `include/EarnProject.h:37–41` |
| 09, 10 | Most recent/second-most-recent disability period: 1–8 onset `MMDDYYYY`, 9–14 disability entitlement `MMYYYY`, 15–20 first waiting-period month `MMYYYY`; prior periods also have 21–26 cessation `MMYYYY`, 27–36 PIA at cessation, 37–46 MFB at cessation | `piadata/DisabPeriod.cpp:171–257`; `piaread.cpp:454–529` |
| 16 | Worker name, rest of line. Use an ASCII string without line breaks, including vertical tab, form feed and the file, group and record separators. | `piaread.cpp:628–630` |
| 22–29 | Up to ten earnings amounts per row, each right-aligned in 11 columns, two decimal places. Rows cover the entered span: from record 07's year (else record 06's first year) to record 08's year (else record 06's last year). A row's first year is the span's first year + `10 × (record−22)`. A case may have no rows; SSA's writer omits them when no year has the entered earnings type (`anyEntered()`) | `piadata/piareadAny.cpp:183–197`; `piadata/piawriteAny.cpp:130–158` |
| 69–83 | Up to fifteen consecutive family members. 1–2 BIC, 3–10 birth `MMDDYYYY`, 11–16 entitlement `MMYYYY`, and only for BIC `W`, 17–24 onset `MMDDYYYY` | `piaread.cpp:539–561` |

Survivor cases ignore a worker entitlement in record 03; family-member entitlement
dates govern. The adapter therefore represents worker entitlement as `None` for
survivors and writes `032000000`, as SSA's writer and sample files do. For current
disabled workers record 09 has only the first twenty payload columns: SSA's reader
skips the cessation month, PIA and MFB when the benefit type is disability
(`piaread.cpp:480–489`), so the adapter rejects them there. Prior disability periods
include cessation and amounts. Record 10 is the older period, not an arbitrary
second event.

The family BIC has **two characters**, often a trailing space. `B ` is aged spouse,
`B2` spouse caring for a child, `B6` divorced aged spouse, `C1` etc. child, `D ` aged
widow(er), `D6` divorced aged widow(er), `E ` surviving parent caring for a child,
`W ` disabled widow(er), and `W6` divorced disabled widow(er). Source:
`piadata/Bic.cpp:13–27` and `:85–145`. The data format does not encode a family member's sex.
It must not be invented from the worker's sex or BIC.

The full vendor format also supports these records. The adapter passes them
through verbatim as `Case.extra_records`: records 05, 11–15, 17–21, 30–68 and
84–97. SSA reads their payloads in `piadata/piaread.cpp` and
`piadata/piareadAny.cpp`; the adapter checks only that each has a two-digit type,
appears once and has no line break, by the same rule as the worker name. Record 20 indexes its digits from the entered span's
first year, like rows 22–29.

| Record(s) | Meaning |
| --- | --- |
| 05 | Social Security Statement month and planned retirement age; Statement cases are outside this adapter |
| 11 | Military service periods |
| 12 | Worker noncovered pension (10 columns), optionally starting month (6) |
| 13–15 | One-column totalization, statutory blindness, deemed-insured flags |
| 17–19 | Worker address lines |
| 20 | One earnings-type digit per year: 0 entered, 1 maximum, 2 high, 3 average, 4 low; see `include/EarnProject.h:24–29` |
| 21 | One tax-type digit per year |
| 30–37 | Medicare-only earnings |
| 38 | Noncovered pension after reservist removal |
| 39 | Prior retirement entitlement and cessation months |
| 40 | Assumption start year (4), COLA assumption (1), average-wage assumption (1), wage-base method (1) |
| 41–44, 45–54, 55 | Projected benefit increases; catch-up increases; title |
| 56–59, 60 | Average-wage projections; title |
| 61–64, 65–68 | Projected regular and old-law wage bases |
| 84–94 | Railroad earnings and quarters of coverage |
| 95 | Summary total quarters (3), post-1950 quarters (3) |
| 96 | Annual quarters of coverage |
| 97 | Annual child-care-year indicators |

The Python API does **not** claim to validate all statutory eligibility or all
opaque payloads. It validates the structural typed subset and delegates SSA data
checks to the program. It accepts exact-cent, nonnegative earnings and fills
missing entered years with zero. Histories are at most 80 years within 1937–2100;
the calculator can impose tighter limits for a particular case. It fails on
duplicate records, incomplete typed fields, projection years outside record 06's
span, a projection percent not in `%6.2f` form, entered earnings outside the
entered span, out-of-order records, surplus earnings rows, nonconsecutive family
rows, cessation fields on a current disability period, and a survivor record 03
other than `2000000`. The typed adapter requires increasing record-number order: record 03
after record 04 would reset the vendor's calculation month. The legacy format
supports additional partial disability/date encodings, which the adapter rejects.

`from_dict` rejects unknown keys at every level (case, disability period, family
member, projection) and missing required keys, so a misspelled optional key such
as `benefit_data` fails instead of leaving `benefit_date` at its default.
Only omission or JSON `null` leaves an optional date unset. Birth, death and
onset dates require an explicit day. The adapter accepts `1930-01-15` and
`19300115`, and ISO week dates with a weekday (`1930-W03-3` or `1930W033`).
These four forms must match the whole string using ASCII digits. The adapter
rejects trailing characters and week-only dates such as `1930-W03` and `1930W03`.

When present, `family`, `disability`, `extra_records` and `earnings_years` must
be JSON arrays. Explicit `null` fails. The required `earnings` field is an
object. Span and projection years are integers. Earnings keys must be four
ASCII digits, so `"01978"` cannot replace `"1978"` when the adapter converts
years to integers. The JSONL reader rejects repeated keys before building a
dictionary.

Earnings, cessation amounts and projection percentages are decimal strings.
They require ASCII digits before the optional decimal point and at least one
digit after a point. The adapter rejects a leading point (`.50`), leading plus
sign (`+12.34`), trailing point (`1.`), underscores, exponents and any
trailing characters. Values must be exact multiples of 0.01. Only percentages
may have a minus sign. Signed money,
including `-0.00`, fails input validation.

## Output

For retirement/disability there is one worker row followed by zero or more family
rows. Survivors have family rows only. Every row begins `SSS-SS-SSSS MM/DD/YYYY`.
The next fields use a minimum width of eight and can abut without whitespace.
The output stream uses fixed point (`vendor/anypiab/anypiabdoc.cpp:157`
and `vendor/oactobjs32/misc/genfile.cpp:33–41`). The worker and family rows use
space padding and two decimals (`anypiabdoc.cpp:286–289,319–324`). The parser
reads through the second fractional digit and checks the left padding for
each amount. It reads `-0.00` as `0.00` and rejects other negative amounts,
exponents and values with a different number of decimal places.

| Row | Following fields |
| --- | --- |
| Worker | PIA, MFB, rounded worker benefit; space; fixed-width age text; space; one-character computation method; space; combined insurance `T`/`F` |
| Family | Worker PIA, worker MFB, full auxiliary/survivor benefit, rounded auxiliary/survivor benefit; space; one-character method; space; two-character BIC; space; combined insurance `T`/`F` |

Worker years use at least three columns and fit an unsigned 16-bit integer.
Months use two columns, range from 0 to 11 and take a padded singular at 1
(`vendor/oactobjs32/misc/age.cpp:51–54,83–88`, `include/age.h:31–34`).
Both row types require a method code emitted by `piadata/Pifc.cpp:24–75`,
including the blank code. Only a widow(er) can have method `W`. Within a
case all other rows must share a method ([contract §4](CONTRACT.md#4-limits-of-the-evidence)).

The primary row does not output a BIC; the adapter labels it `A ` based on its
worker role. No AME/AIME columns are enabled in this build. The only other line
`savecase()` writes is `Need annual pre-1951 earnings in prior case`, after a case's
rows (`anypiabdoc.cpp:315–336`). Errors go to stderr. `parse_output` accepts that
message once at the end of a case. It raises `ValueError` on an unexpected line,
a truncated SSN, a blank line, a message before or between rows, or an unfinished
last line.
Statement output has a different layout and is outside `parse_output`'s supported
domain.

The final insurance flag is a combined condition constructed in
`anypiabdoc.cpp:260–268`. Some fully/totalization status codes set `F`, and a
disability case additionally requires disability-insured status. Distinct fully,
currently, and disability-insured values **are not printed**. `nonins()` and
`disinsout()` calls are commented out (`:217–219`). JSON therefore emits
`insured_status.combined` and leaves `fully`, `currently`, and `disability` null.
Those nulls mean unavailable from this output, never uninsured. All family rows
repeat the worker insurance flag (`anypiabdoc.cpp:313,328`). The runner rejects
disagreement within a case. See `COVERAGE.md` for calculation coverage.

## Python use and reproducible checks

`cases.py` is standard library only. Public types are `Case`, `Month`,
`DisabilityPeriod`, `FamilyMember`, and `BenefitType`. `dumps`/`loads` operate on a
single `.pia` case; `dumps_many`/`loads_many` operate on a concatenated batch.
`to_dict`/`from_dict` use ISO dates/months and exact decimal strings; their JSON
adds `earnings_years`, `backward_projection` and `forward_projection` to the case
fields. `parse_output` returns a dictionary with PIA, MFB, benefit rows, insurance
and messages, and `check_beneficiaries` lists how parsed rows differ from
`expected_beneficiaries`. `run_cases.run_case` and `run_raw` add process
diagnostics and the status above; `run_raw` takes the expected rows as an argument
and otherwise reads them from its input with `loads`.

`tests/fixtures/typed-examples.json` holds a typed case for each of SSA's 31
example inputs. The tests check that each encodes to SSA's record text byte for
byte and decodes from it, that SSA returns byte-identical output for both
(including line endings), and that SSA's fresh detailed report prints each
entered post-1950 amount at its year,
capped at the OASDI taxable maximum (`vendor/oactobjs32/piadata/awbidtnf.cpp:48–68`).

```sh
HYPOTHESIS_STORAGE_DIRECTORY=$PWD/anypia/work/hypothesis \
UV_CACHE_DIR=$PWD/anypia/work/uv-cache \
uv run --with pytest --with hypothesis pytest -q anypia/tests \
  -o cache_dir=anypia/work/pytest-cache --basetemp=anypia/work/pytest-temp

UV_CACHE_DIR=$PWD/anypia/work/uv-cache \
uv run --with pytest --with hypothesis anypia/run_cases.py \
  --count 1000 --seed 0 --output anypia/work/generated.jsonl
```

Redirect long-command stdout/stderr to a log under `anypia/work/` and append its
exit code. The generator cycles retirement, disability and survivor families with
deterministic seeded earnings and some spouses/children. Earnings start no earlier
than 1978; entitlement/benefit dates end by 2024, avoiding forecast assumptions.
These are structurally valid ordinary families, with acceptance measured by the
actual run. They do not exhaust statutory edge cases. The runner defaults to
`work/build/anypiab`, writes per-case inputs and logs under `work/generated`, emits
one JSON line per attempted case, and saves aggregate counts in `summary.json`.
`--input PATH` accepts typed case JSONL instead of generated cases.
