`guide-examples.json` holds the amounts we transcribed by text extraction from
SSA's *Social Security Benefit Calculator User's Guide*, PDF pages 65–75,
Wayback snapshot `20260824100959`. The guide computes its examples at
computation year 2026. We checked that the extraction contains each sample
number 1 through 30. Amounts stay decimal strings, independent of the built
calculator's results.

`batch-examples.pia` is the data-only `anypiab.pia` member of the pinned
`anypiabz.zip` download recorded in `../../SOURCES.tsv`, with LF line endings. It
holds the same 30 numbered examples, and their record 40 assumption years read
2026. We neither extracted nor ran the shipped executable. This small fixture
copy keeps the numeric checks reviewable without the ignored vendor directory.

`typed-examples.json` holds a typed case, in `cases.to_dict` form, for each of
the 31 example inputs: `guide-1` to `guide-30` and `embedded-source-sample`. We
wrote it once from the record text, and the tests read it as committed.
`../test_typed_examples.py` checks it four ways that don't depend on each other:

- `cases.dumps` of each typed case reproduces SSA's record text byte for byte,
  and `cases.loads` of that text gives the typed case. The only normalization is
  LF line endings, with a newline after the last record.
- SSA's output for the typed case and for the raw text agree byte for byte, and
  so do their detailed reports apart from the run date.
- SSA's fresh detailed report must print the lesser of each entered post-1950
  amount and that year's OASDI taxable maximum. The test transcribes the
  1951–2025 portion of `AwbiDataNonFile::baseOasdiData` from
  `vendor/oactobjs32/piadata/awbidtnf.cpp:48–68`. SSA prints the limited amount
  in `piaout/OnePage.cpp:84–102,246–270`. Of 432 comparisons, 429 equal the
  input. Sample 16 reaches the maximum in 1963 ($4,800) and 1968 ($7,800).
  Sample 8 reaches it in 2012 ($110,100).
- Dates, beneficiaries and earnings by year that the guide states for 14 samples
  match the typed cases.

`known-differences.json` lists the guide examples this build does not reproduce:
samples 1, 2, 5, 8, 10, 18 and 21. The `observed` field pins every guide
comparison, including values that match. The `output` field records the full text
of the batch output from the pinned build, including the final newline. Both must
match exactly for `test_documented_example` to xfail. The detailed report has
separate checks for selected fields. If a listed example starts to match the guide,
the test passes and warns that the entry has gone stale.

The pinned calculator source declares `BaseYearNonFile::YEAR = 2025` and
`TR_YEAR = 2025` (`vendor/oactobjs32/include/BaseYearNonFile.h:30,36`), while
the guide computes its examples at 2026. We have not established that this gap
causes any of the seven differences. Changing only record 40's first field from
2026 to 2025 leaves SSA's output unchanged for samples 1, 2, 5, 8 and 18;
samples 10 and 21 change and still differ from the guide. That field positions
the user-entered assumption series in records 41–44, 56–59 and 61–68
(`piadata/piaread.cpp:646–661`, `:703–719`, `:771–809`), which only samples 10
and 21 carry. It does not set the compiled base year, so this change cannot
confirm or rule out the base year as a cause.

SSA's source also embeds a different “Sample 1” in `AnypiaTestDoc`, without
documented expected amounts. It is a separate source example, not a duplicate of
the guide's sample 1, and we report it apart from the 30 numeric baselines.
`embedded-source-sample.pia` translates the exact assignments at
`vendor/anypiab/anypiatestdoc.cpp:133–157` into records. In particular the source
calls `setFirstYear(2004)` after initially calling it with 1962, so only 2004
is a maximum-earnings input year and SSA projects earlier years backward
with average wage increases. The source sets pre-1978 total and post-1950
quarters to 64; record 95 preserves both values. Record 40 uses 2025, the
source's computation year. We read this translation from code; it does not
reconstruct the unrelated guide sample. `test_embedded_source_example` runs the
native `AnypiaTestDoc` entry point in `work/build/anypiatest` and the translated
records through `anypiab`, and requires byte-identical output.

For the five post-1973 widow examples, a family output row with method `W`
exposes the selected reindexed PIA in its `fullBenefit` column: source
`piadata/piacal.cpp:205–214` assigns `widowMethod.piaEnt * benefitFactor`, and
`piadata/piaparms.cpp:1198–1240` sets that factor to 1.0 for these dates. We
read this mapping from code.

In sample 22 the child-care method sets the PIA, so SSA's detailed report stars
that PIA and lists every other applicable method's PIA except the ordinary
wage-indexed one (`piaout/OnePage.cpp:145–184`). The test compares the guide's
regular PIA, $1,468.00, with the report's `Wage-Indexed Formula Non-Freeze (1977
Act) PIA` line, which prints $1,468.00. Taking that line for the guide's regular
PIA is our reading. With it, sample 22 reproduces all three of the guide's
fields.

Calculator source credit: Social Security Administration, Actuarial Services.
