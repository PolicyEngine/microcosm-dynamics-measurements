# SSA calculator harness contract

The open-source dynamic microsimulation model will use this build to compare
benefits one case at a time.

## 1. Supported inputs

We support only a [typed JSON case](FORMAT.md) read and serialized by
`cases.py`, or SSA's pinned samples in [tests/fixtures](tests/fixtures/README.md).
These include the 30 guide cases and the record translation of the embedded
source example. Arbitrary calculator files are unsupported. We recognize a
typed case by its bytes, so an identical copy counts as the same input.

## 2. What a result means

**Input.** SSA receives exactly the records the typed case specifies. Amounts
and dates must match their entire fields. Extra records specify literal text.
SSA interprets their payloads and decides eligibility.

**Evidence.** A `ran` result preserves the whole batch output from this run,
including line endings, and accounts for every expected beneficiary in order.
The reported amounts and method codes are what SSA printed. Comparisons and
summaries must belong to the current run. A guide difference counts as pinned
only when both the compared values and every output byte match.

**Refusal.** SSA exits 1 and 2 mean `refused`. A harness refusal names the
input error. Neither is a `ran` result. Missing rows, unreadable output and
process failures also cannot count as successful calculations.

## 3. Before launch

The harness refuses any other input before starting SSA. Invalid case data
raises `ValueError` with the reason. Raw records must reproduce the typed
serialization after converting CRLF to LF only, even with caller-supplied
beneficiaries. A missing final LF is an error. SSA reads through LF and can
drop an unterminated record (`vendor/oactobjs32/piadata/piaread.cpp:70–71,83–85`).

## 4. Limits of the evidence

The parser reads the non-Statement rows and final message in
`vendor/anypiab/anypiabdoc.cpp:283–336`. It does not recalculate benefits or
infer separate insurance decisions from the single flag (lines 260–268).
The earnings check reads selected fields of the detailed report. It does
not validate unrelated report text. Three proposed corruptions cannot come
from this build on a supported input. Paths below start at `vendor/oactobjs32/`.

- **Age.** SSA cannot omit required spaces, use the wrong singular or print 999999 years.
  It uses 16-bit unsigned years, space padding and a padded singular for one
  month (`include/age.h:12–13,31–34`, `misc/age.cpp:51–54,83–88`,
  `../anypiab/anypiabdoc.cpp:308–313`). Three-digit years are possible.
- **Method.** A worker or child cannot have method `W`, and children cannot
  have different methods in one case. SSA selects one worker method, copies
  it and overrides only a reindexed widow(er) with a higher PIA
  (`piadata/PiaCalLC.cpp:443–512,555–567`, `piadata/piacal.cpp:198–215,1805–1813`,
  `include/Secondary.h:94`, `include/bic.h:138–139`). The parser cannot tell which formula should win.
- **Earnings.** Doubled or misplaced commas cannot occur in a printed amount.
  The report stream groups digits in threes and prints two decimals
  (`include/NumPunct.h:20–26`, `misc/PageOut.cpp:18–23`,
  `piaout/OnePage.cpp:84–102,246–265`). The check stops at the token boundary.
  It does not check for stray text separated from the amount by whitespace.
