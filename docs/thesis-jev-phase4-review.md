# Phase 4 review — November 23, 2026 (Pacific)

Repository review snapshot. The canonical artifacts and scripts are under
`/Users/yiming/Desktop/stock-knowledge-pipeline/research/thesis-led/phase-4/`.
Relative artifact paths below refer to that research directory. No backend integration
or deployment accompanies this phase.

**Execution complete; pause for review before Phase 5.** Jev is promising for cheap
evidence triage. This experiment does not justify treating it as a financial
forecaster, calibrated probability service, or trading decision maker. No application
integration was made. The comparison does not establish superiority over Claude.

## What ran

150 constructed claim/excerpt cases from 15 retained publisher documents: 50
development cases from five issuers and 100 heldout cases from eight different
issuers/10 documents. NVIDIA/AMD/Oracle/Amazon/IEA were development; heldout covered
Broadcom/Micron/Samsung/SK hynix/Microsoft/Alphabet/Meta/TrendForce, including
customer, supplier, hardware and industry evidence. Whole issuers were separated;
financial themes and claim templates were shared. These are not 150 independent,
naturally sampled investment judgments.

Every model received the same claim and excerpt content without reference labels,
typed facts, other answers, tools or trading access. Jev received individual cases;
Claude received batches. The rubric, inputs, labels, code, thresholds and metrics
were hashed before calls. There was no development tuning, retry or reroll.
Thirty paired reversed-option probes did not increase the primary sample size.

## Results and the comparison failure

| Measure | Jev 1.14.0 | Claude Opus 5, post-hoc partial-answer diagnostic |
|---|---:|---:|
| Heldout answers returned with valid case schema | 100/100 | 98/100 |
| Matches to frozen labels, all planned cases | 95/100 | 92/100 |
| Explicit material contradictions detected | 30/30 | 29/30; one omitted |
| False support among 60 non-support cases | 0/60 | 0/60 |
| Macro F1, omissions count as failures | 0.9457 | 0.9228 |
| Three-class Brier score, returned valid cases only | 0.0621 (N=100) | 0.1180 (N=98) |
| Natural-log loss, returned valid cases only | 0.1010 | 0.2366 |

**Claude's three primary batches were incomplete:** 46/50, 49/50 and 49/50.
Their JSON was well formed and their returned IDs/probabilities valid. The frozen
whole-batch validator therefore rejected all three; the formal baseline has zero
accepted primary batches, not evidence of zero reasoning ability. Its fourth
30-case probe batch was complete. Raw answers and rejected receipts are preserved.

The table's Claude column is explicitly **post-hoc**: it scores only unchanged,
exact-ID answers and counts all omitted cases as incorrect. No missing answer was
inferred, ID corrected, or call repeated. This diagnostic avoids conflating batch
format reliability with semantic accuracy, but cannot repair the planned comparison.
The whole-batch acceptance choice was too brittle for this benchmark; a future
registration should validate cases individually while retaining missing-case failures.

Jev development was 45/50; Claude's partial diagnostic was 43/50 (46 returned).
Jev's predeclared 0.9 maximum-probability threshold covered 90/100 heldout cases,
with one reference-label mismatch and zero false-support answers. All six numeric
triage criteria passed under the frozen labels. That is a screening gate, not
authorization to integrate or a claim of calibrated probabilities.

The limited deterministic EPS parser answered 5/50 development and 8/100 heldout
cases, all matching their reference labels. Its low coverage is explicit; use code
for supported arithmetic/basis checks and do not extrapolate 8/8 to general evidence.

Jev had zero label flips across 30 paired option-order probes; mean probability
total-variation shift was 0.021. Claude's partial diagnostic had one flip among
29 available pairs. Option-order and ordinary call variability cannot be separated
with one pair; no stability guarantee follows.

## Source and label audit changes the interpretation

The reference fixtures are anchored to retained source text, but the initial audit
missed packet-design weaknesses. These were found during error review and preserved
in a separate post-hoc audit; the frozen labels and reported primary results remain
unchanged. There is **no independent human annotation panel**.

1. **IEA attribution was missing from the model input.** The private capture has an
   IEA URL, but the public title and excerpt omit the publisher. Jev's four
   insufficient answers to IEA-attributed claims are defensible. They should not be
   called proven reasoning mistakes. A future packet must include publisher/URL.
2. **Seven time-sensitive claims have debatable reference labels.** The typed
   absent-fact rule labeled them insufficient, while future-period completion or
   explicitly future deployment can reasonably imply contradiction. Both models
   often used that reading. This needs source-based adjudication, not majority voting.
3. **Meta's EPS excerpt lost useful context.** The full captured table confirms
   $3.83 Q3 2026 EPS, but the model saw a short counterfactual sentence without its
   litigation/basis header. Preserve complete table/period context next time.
4. **Cash proceeds versus unrealized gains remains a subtle claim-construction
   issue.** A reported gain does not reveal separate cash-sale proceeds. The frozen
   insufficient label is retained, but a contradiction reading of the conflation
   is understandable and should be independently reviewed.

A post-hoc sensitivity excludes **all 10 IEA cases and all seven temporal cases**,
including correct answers, without relabeling or additional calls. Heldout remains
95 cases: Jev matches 93; Claude's partial diagnostic matches 92, with two omissions.
The issuer-cluster bootstrap interval for their accuracy difference is approximately
**−2.6 to +4.3 percentage points**. No superiority conclusion is justified. This
sensitivity is not a new heldout test and does not certify the remaining labels.

Eight issuer clusters and shared templates give weak uncertainty estimates.
Bootstrap intervals for zero observed false support are degenerate; they are not a
valid claim that the true false-support rate is zero. Class balance is artificial,
so these Brier/log-loss values do not establish real-world probability calibration.

## Usage and verification

| Route | Calls | Reported input | Output | Summed call latency |
|---|---:|---:|---:|---:|
| Jev API, pinned 1.14.0 | 180 | 148,211 | 8,439 | 13.24 seconds |
| Claude Code subscription, Opus 5 | 4 | 64,786 | 14,265 | 162.72 seconds |

Jev median request latency was 0.063 seconds, p95 0.099 seconds; this excludes the
intentional 0.1-second inter-call throttle. Claude median batch latency was 43.24
seconds. Estimated Jev charge: **$0.006224862**, using the captured published
[$0.042/million input-token rate](https://docs.typesafe.ai/models), output free.
This is a rate-times-usage estimate, not an invoice. It is below the $0.05 ceiling.
All usage was reported; cached Claude input is included. All four baseline calls
used the saved subscription route; CLI API-equivalent cost fields are not bills.
The user's previously confirmed disabled usage-credit setting was not reverified.

Coordinating-chat research/coding/tool overhead is additional and unmetered. The
phase registration and per-call admissions preceded inference; the weekly aggregate
ledger was written after reconciliation and is labeled as such. No hidden additional
analyst calls or human-labeling calls occurred.

Eight harness tests passed. Verification reproduced scoring and checked 24 frozen
file hashes, all 15 source captures/exact offsets, 180 Jev and four Claude receipts,
request identity, served model IDs, admission times, token caps and no incomplete
transactions. This verifies retention/accounting, not the validity of every label.
The deployed application/database, source library and completed technical pilot
were unchanged by this phase.

## Recommendation for review

Keep Jev outside the production decision path. It merits a **small monitored evidence
triage trial**, after packet attribution and temporal-label rules receive independent
review. It could flag “check this claim” and suggest relevant evidence; the main
analyst and deterministic checks retain responsibility. Do not turn a Jev confidence
number into an investment probability or allow it to suppress evidence automatically.

Do not spend another model budget rerolling this same benchmark. A fresh prospective
set of naturally occurring claims would test a more useful distribution and avoid
optimizing to these templates. Phase 5, if approved, remains a separate forward
forecast-registration experiment; this evidence check does not validate it in advance.

## Files and safe reproduction

- `PROTOCOL.md`, `registration.json`, `pricing.json`: frozen design and rate evidence.
- `public/`, `private/`: label-blind packets versus source fixtures/reference labels.
- `jev/`, `baseline/`: admissions, original answers, failures, usage and timing.
- `results/metrics.json`: frozen strict scoring; `results/errors.json`: all mismatches.
- `results/partial-baseline-diagnostic.json`: explicitly post-hoc partial scoring.
- `results/label-audit.json`: source issues and exclusion sensitivity.
- `results/verification.json`, `usage.json`: integrity and cost/usage receipts.

From the planning project directory, these commands make **no model calls**:

```bash
python3 -m unittest discover -s research/thesis-led/phase-4 -p test_evaluation.py -v
python3 research/thesis-led/phase-4/verify.py
```

Do not invoke the inference runners to improve answers or remove receipts. This
experiment is complete. Phase 5 is paused for the user's review.
