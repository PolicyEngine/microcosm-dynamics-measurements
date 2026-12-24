# Microcosm Dynamics' benefit rules beside SSA's Detailed Calculator

The Social Security Administration's actuaries publish the source code of a Detailed Calculator, which works out one worker's and family's benefits at a given date. We gave 10,800 invented families to that calculator and to the benefit code of Microcosm Dynamics, PolicyEngine's open-source dynamic microsimulation model. For 9,225 families, the two programs state the same amounts, to the cent and at every date we compare. For another 832, both find that the worker lacks the work credits for a benefit. In 675 more the amounts differ, and we trace each difference to one or more of five rules. Of the last 68 families, our code declines 47, 11 have a widow or widower without a right to benefits on the record, and ten stay open.

| What the two programs say | Families |
|---|---:|
| The same amounts at every date | 9,225 |
| The worker has too few work credits | 832 |
| Different amounts, all of which we trace to five rules | 675 |
| Our code declines to calculate | 47 |
| A widow or widower without a right to benefits on this record | 11 |
| Open: the five rules don't settle the whole family | 10 |
| **All families** | **10,800** |

We built the families to reach the edges of the rules. Some workers fall one quarter short of insured status, four in five have a birthday on the first or second of a month, and some earn more than the taxable maximum. We didn't draw them to match real beneficiaries, so the counts don't say how often a rule matters among them.

## The five rules

In 369 of the 675 families, our code takes a step from the Social Security Act or SSA's manual that the calculator leaves out. The calculator gives an amount for one date at a time, so it holds no earlier amount to compare in the $1 test. In 299 families, the calculator applies a rule that our code doesn't calculate. The other seven have one difference of each kind.

| Rule | Families | SSA's calculator | Our code | Monthly gap for one person: median family, widest family |
|---|---:|---|---|---|
| Delayed credits in a widow's or widower's benefit: [42 U.S.C. 402(e)(2)(C)](https://www.law.cornell.edu/uscode/text/42/402), [RS 00615.710](https://secure.ssa.gov/apps10/poms.nsf/lnx/0300615710) | 272 | Leaves out the credits that the worker earned before death | Adds them | $102, $1,004 |
| The $1 test for a recomputation: [42 U.S.C. 415(f)(4)](https://www.law.cornell.edu/uscode/text/42/415), [RS 00605.501](https://secure.ssa.gov/apps10/poms.nsf/lnx/0300605501) | 97 | Works out each date afresh | Keeps the old amount when another year of work adds less than $1 | $0.30, $0.90 in the basic amount |
| Special minimum benefit: [42 U.S.C. 415(a)(1)(C)(i)](https://www.law.cornell.edu/uscode/text/42/415), [RS 00605.070](https://secure.ssa.gov/apps10/poms.nsf/lnx/0300605070) | 181 | Uses it when it's higher | Doesn't calculate it | $9, $73 |
| Reindexed benefit for a widow or widower: [42 U.S.C. 402(e)(2)(B)](https://www.law.cornell.edu/uscode/text/42/402), [RS 00615.302](https://secure.ssa.gov/apps10/poms.nsf/lnx/0300615302) | 109 | Uses it when it's higher | Doesn't calculate it | $21, $223 |
| Transitional guarantee: [42 U.S.C. 415(a)(4)(B)(i)](https://www.law.cornell.edu/uscode/text/42/415) | 7 | Uses it when it's higher | Doesn't calculate it | $14, $30 |
| Delayed credits and special minimum | 7 | | | $22, $78 |
| Special minimum and reindexed benefit | 2 | | | $15.50, $25 |

We take each gap at the family's last date, and in every row but the $1 test we leave out workers who go on working. A rule that raises one person's amount can lower another's, because the family maximum caps what a family shares. Where a special minimum or a reindexed benefit is the only difference, it never gives the worker or the widow less than our code does in these families. A child or a spouse sometimes gets less.

In 16 of the 832 families whose worker lacks the credits, the programs also print different amounts. The $1 test explains 13 of them and the transitional guarantee three, and the table leaves them out.

For each rule, we took one family whose amounts differ and simplified it as far as the difference allowed:

- **Delayed credits.** A worker dies in September 1990 at 68, having never claimed, and leaves a disabled widow of 54. Our code adds 5% for the 20 months in which the worker had enough work credits and had passed full retirement age, and it gives the widow $314 a month. The calculator gives $299.
- **The $1 test.** A worker claims in December 1987 at 62 and earns $500 in 1988, which would add 30 cents to the basic amount in January 1989. Our code keeps the basic amount at $390.00. The calculator states $390.30.
- **Special minimum.** A worker with 26 years of low wages becomes disabled in 1984 at 61. The calculator gives the special minimum of $285 a month. Our code gives $281 under the ordinary formula.
- **Reindexed benefit.** A worker dies in 2010 at 39. The widow claims in July 2018 at 54, as a disabled widow. The calculator indexes the worker's wages to 2015, where the ordinary formula stops at 2008, and gives her $723 a month. Our code gives $676.
- **Transitional guarantee.** Congress wrote the guarantee for workers who turned 62 from 1979 through 1983. A worker born on 1 January 1922 turns 62 on 31 December 1983, because SSA counts an age from the day before the birthday, and claims in January 1984. The calculator gives $72 a month under the guarantee, and our code gives $56.

[`compare/runs/smallest/`](compare/runs/smallest) holds each of these simplified families in full, with both programs' answers. It also holds one for each pair of rules and each of the ten open families.

## What we compare

We drew 1,800 families of each of six kinds:

- retired workers;
- retired workers with a spouse, a divorced spouse or children;
- survivors of a worker who died;
- disabled workers, about half of them with relatives;
- workers within a quarter of insured status;
- retired workers who go on working after they claim.

For each family we compare the finding on insured status, the worker's basic amount (the primary insurance amount), the family maximum, the worker's payment, and each relative's benefit before and after reductions. We compare them in the first month of benefits, each January after it and a last month, from 1983 through 2024. For workers who go on working, we compare the basic amount and no payment, so 1,564 of the 9,225 families agree on that amount alone.

Each family has one earnings record, and nobody in it has a pension from work outside Social Security. So the comparison doesn't reach benefits on two records, the government pension offset or the windfall elimination provision. The calculator's batch program applies neither the retirement earnings test nor the limit on the benefit of a widow or widower whose spouse claimed early, so we compare neither. No worker turns 62 before 1983, so the families reach one of the guarantee's five years, the last.

## What agreement leaves open

- **A shared error.** If both programs misread a rule in the same way, they agree.
- **What we hand to our code.** The comparison program works out how many months early or late each person claims and which years of earnings count, and our code takes them as given. Agreement says nothing about how the model arrives at them, or about the people and earnings it simulates.
- **Insured status.** We ran the calculator's batch program, which prints one yes or no for insured status. The calculator's full report gives the number of work credits, and we haven't compared that number.
- **Our build of the calculator.** SSA's guide prints 30 examples worked out for 2026, and we built the 2025 source. The build reproduces every figure in the 22 examples that, like our families, set no assumptions for benefit increases or average wages. It also does so in one of the eight that set them, and we haven't found out why the other seven differ.
- **Our reading of the differences.** To trace a difference to a rule, a third program works out both answers again from the family's record. A family that someone builds by hand at the edge of a rounding step or a rule could still get a wrong label.
- **Coverage.** We call a rule covered when the calculator computes it and our build reproduces every example that SSA documents for it. We haven't yet matched the guide's examples to the rules, so we call no rule covered.
- **The 47 families that our code declines.** Each includes a relative old enough to have drawn a reduced benefit before 1978. SSA's manual ([RS 00615.005](https://secure.ssa.gov/apps10/poms.nsf/lnx/0300615005)) sets later amounts from that history, and the invented record doesn't give it.
- **The 11 families whose widow or widower has no right to a benefit.** The worker had enough recent work credits for a child's benefit and too few for a widow's. The calculator prints an amount anyway. Our code refuses such a family, so the comparison program told it that the worker had full credits.

## The ten open families

- **Four workers who go on working.** One year's work adds $1 or more in our code and less than $1 in the calculator, because our code still holds the lower amount from the year before. In three of the four, both programs end on the same basic amount. In the fourth they end 40 cents apart, at $1,293.40 and $1,293.80.
- **One retired worker with a child.** SSA rounds each indexed wage to the cent ([20 CFR 404.211(d)(3)](https://www.law.cornell.edu/cfr/text/20/404.211)). The calculator does so, and our code wrongly averages the wages unrounded. The worker's average monthly earnings come to $1,652 in the calculator and $1,651 in our code, and the basic amount to $1,077.00 and $1,076.70. The payments come out the same.
- **Two widows.** The calculator gives the reindexed benefit, and the worker's own amount came from the special minimum. The Act asks that section 415(a)(1) set the worker's amount, and that section holds the special minimum. SSA's manual reserves the reindexed benefit for workers whose amount came from the formula that Congress passed in 1977.
- **Three survivor families.** Each has children and an older widow or surviving divorced wife, on the record of a worker with too few credits for a widow's benefit. Both programs give the children the same amounts. Our code declines to calculate for the whole family, because the record doesn't say whether the older woman drew a reduced benefit before 1978.

Four of these ten workers lack the work credits for any benefit: the retired worker with a child, and three of the four who go on working. Both programs say so and state what the amounts would be.

## Versions and data

We ran both programs on 22 December 2026 and labeled their saved answers with the comparison program in [`compare/`](compare) on 24 December. The saved files carry earlier labels, which give `survivor-217` and `survivor-407` in `seed-520317407.json.gz` the special minimum alone. This page counts both under two rules.

| Source | Version |
|---|---|
| SSA's calculator | Version 2025.2, which we compiled without its Windows interface from the source code that the Internet Archive saved from [ssa.gov](https://www.ssa.gov/OACT/anypia/source.html) on 2 September 2025 |
| Our benefit code | [PolicyEngine/microcosm-dynamics](https://github.com/PolicyEngine/microcosm-dynamics) at `e5ef3a976f83589812e3b0d549a99de8d46c8239` |
| Benefit parameters | [PolicyEngine/policyengine-us](https://github.com/PolicyEngine/policyengine-us) at `4e4999a38914e17cd5d3ade32a4f29178f524c60` |

[`compare/runs/`](compare/runs) holds both runs as we saved them, with every family's record and both programs' answers:

| File | Families | SHA-256 of the unpacked file |
|---|---|---|
| `seed-0.json.gz` | 300 of each kind, seed 0 | `b06a90a2ce9ccda90f66a47caad6a74a17559453db212872a43fb1f20408f438` |
| `seed-520317407.json.gz` | 1,500 of each kind, seed 520317407 | `61d3d9845ab8f433968489f5f56bd880c5f748401a57a00b01abd6d2a4f8db2d` |

[`README.md`](README.md) gives the commands that build the calculator and run the comparison. [`SOURCES.tsv`](SOURCES.tsv) gives the address and hash of each SSA and Boost file we downloaded, and [`compare/ours.tsv`](compare/ours.tsv) gives the commit and hash of each file of our benefit code and its parameters. We credit the calculator to the Social Security Administration, Actuarial Services.
