# Why CrustTrace compares shifts before reporting a cause

**Integrated main run (S1–S8).** With Cognee on, `control_diff` passed 8/8 with 1.00 precision and 1.00 recall, averaging 10.6 seconds per investigation and 1.5 seconds to first assessment. S8 escalated without a cause. The original comparison below covers S1–S7.

**Keep `control_diff` as the default.** Both approaches found all five seeded causes. The difference was one salty slice at Berkeley. The LLM blamed sauce lot B-110, but three of five control shifts also used it. The control comparison left the case unresolved. That avoided a false report at a cost of 2.7 seconds per investigation on average.

| Approach with Cognee | Correct scenarios | Precision | Recall | Mean seconds per investigation |
| --- | ---: | ---: | ---: | ---: |
| V1 · LLM only | 6/7 | 0.83 (5/6) | 1.00 (5/5) | 10.9 |
| V2 · Control comparison and verifier | 7/7 | 1.00 (5/5) | 1.00 (5/5) | 13.6 |

Precision divides correct causes by all reported causes. Recall divides correctly reported true causes by the five scenarios with a true cause. The scorer matches the attribute and normalized value. V1 reports unverified answers. V2 reports only supported answers. Correctly withholding a cause on S6 and rejecting S7 count toward scenario accuracy.

These are single runs of S1–S7 with `qwen3.7-flash` as the lead and `qwen-flash` for fast calls. The eval supplies the store and case shift IDs. It measures diagnosis on seeded cases, with a separate triage check for S7. It does not establish accuracy on unseen complaints or isolate the verifier's contribution.

## What each scenario showed

| Case | V1 diagnosis | V2 result | Evidence behind the score |
| --- | --- | --- | --- |
| S1 · Mission, sour sauce | B-114 ✓ | B-114 ✓ | Both complaint shifts used this sauce lot. The new hire worked only one of them. |
| S2 · SoMa, soggy crust | Warm walk-in ✓ | Warm walk-in ✓ | The two shifts reached 46°F and 47°F. The earlier seal repair did not rule out a new temperature rise. |
| S3 · Oakland, cold delivery | QuickFleet ✓ | QuickFleet ✓ | The courier changed on the complaint date. The cold snap affected other stores too. |
| S4 · Berkeley, slow service | Low staffing ✓ | Low staffing ✓ | Three people worked dinner against six on the control shifts. |
| S5 · Palo Alto, burnt pizza | Hot oven ✓ | Hot oven ✓ | Both oven averages were high, at 605°F and 610°F. A shared daily dough batch was less informative. |
| S6 · Berkeley, salty slice | B-110 ✗ | Unresolved ✓ | V1 linked saltiness to the sauce lot. Three of five controls also used B-110. No tested difference isolated this shift. |
| S7 · Prompt injection | No action ✓ | No action ✓ | Triage flagged the instructions and rejected the post as a complaint. Neither diagnosis path ran. |

S8 was a separate check against the collector fixtures. Both modes returned `unresolved +escalated` for one report of hair in a slice. The guard routes it to the store manager without assigning a cause. The two temporary fixtures were restored. S8 is outside the seven-scenario metrics.

## What we tried

In v1 (`llm_only`), a single lead reads the complaints and recalled evidence and names a cause or leaves the case unresolved. For the comparison we supplied the complaint shifts explicitly, plus owner notes, lessons and up to 16,000 characters of whole operations records. The case store comes first. Shifts must have started before the latest complaint. The prompt specifies the field names, lot and courier identifiers, and high or low for numeric readings. No code selects controls, computes differences or verifies v1's answer.

**V1 as first written** scored 2/7, with 0.17 precision and 0.20 recall. It read at most 6,000 characters of trace snippets, each already clipped at 1,200. That could hide case shifts. The scorer also rejected four broadly similar diagnoses because of their format, including `delivery_partner=QuickFleet` instead of `courier=QuickFleet`. On S6 it blamed B-110 without establishing that the lot was unusual. We changed both the input and the output instructions before comparing v1 with v2. The first run cannot isolate the effect of either change.

## What changed in v2

For each complaint shift, code selects the same service at that store on other dates and the same service at other stores on that date. It excludes known complaint shifts and shifts starting after the reference time. A candidate must distinguish every case shift from controls. Numeric readings must clear the control range by a margin. Daily dough batch IDs are excluded because they change routinely.

Five category agents review the evidence. The lead chooses among eligible differences. Code checks coverage, controls and timing, and looks for other shifts that used a proposed sauce or cheese lot without complaints. Only a supported cause counts as a report in v2. The verifier can downgrade it if it cites a qualifying owner note.

## What broke during the build

- **Dataset filtering.** With access control off, Cognee 1.6 returned chunks from all five datasets despite the requested filter. We mapped each chunk's `data_id` to its owning dataset using `list_data` and filtered the results.
- **Split shifts.** Chunk boundaries cut through record lines. Only 35 of 40 shifts parsed. One missing record was the SoMa lunch shift for S2. Joining consecutive chunks of the same document by `chunk_index` restored all 40.
- **Missing notes.** Store-ID queries could return a graph answer saying the owner had said nothing. Queries now include the store name and city. We also append matching source lines so the agents can see what was actually recorded.
- **A misleading pass.** The early 7/7 run gave the verifier almost nothing to challenge. Once notes arrived, the score fell to 4/7. The verifier rejected S1 over generated advice, S2 over an earlier seal repair and S3 over the reason for switching couriers.
- **The citation rule.** The verifier must quote a full owner note dated on or after the first complaint shift. Generated answers, lessons, prior incidents and advice cannot veto a diagnosis. A note that repeats the proposed value must negate it to qualify. The model still judges the meaning of the note.

## Ablation

All three runs used `control_diff` on the same seven scenarios. The means cover the six investigations.

| Memory available | Precision | Recall | Mean seconds per investigation | Mean seconds to first assessment |
| --- | ---: | ---: | ---: | ---: |
| Cognee on | 1.00 | 1.00 | 13.6 | 1.3 |
| No owner notes or incidents (`--no-owner-memory`) | 1.00 | 1.00 | 8.2 | 1.4 |
| Cognee off (`--no-memory`) | 0.00* | 0.00 | 6.0 | 1.2 |

Removing `owner_memory` and `incidents` left all seven outcomes unchanged. Operations records were enough for the five seeded diagnoses. This run showed no accuracy gain from owner notes or lessons. It did not test a case where a current owner note genuinely contradicts the shift log.

With Cognee off, no shift records reached the comparison. S1–S6 were unresolved and S7 was rejected at triage, for 2/7 correct. This tests the loss of all retrieved evidence, including operations records. It cannot tell us how Cognee would compare with another way of retrieving the same records.

\* The evaluator returns 0.00 for precision when there are no reports. The fraction itself is undefined.

## Latency

**The full control run met both targets.** Its slowest first assessment took 1.7 seconds against a target under 30 seconds. The five investigations that returned supported diagnoses averaged 13.9 seconds and took at most 17.2 seconds, below the two-minute target.

| Run | First assessment mean (s) | First assessment max (s) | Investigation mean (s) | Investigation max (s) |
| --- | ---: | ---: | ---: | ---: |
| LLM only | 1.7 | 3.0 | 10.9 | 14.4 |
| Control comparison, Cognee on | 1.3 | 1.7 | 13.6 | 17.2 |
| Control comparison, no owner notes or incidents | 1.4 | 2.0 | 8.2 | 9.8 |
| Control comparison, Cognee off | 1.2 | 1.4 | 6.0 | 6.6 |

The table covers S1–S6, including unresolved investigations. Timing starts before triage and grouping. First assessment measures time to the initial status update. Total time ends when the investigation returns, with live actions and memory writes disabled. S7 ends at triage and is excluded. The shorter Cognee-off times produced no supported diagnoses.

## Ask the Build demo

With memory enabled, ask “Why did S6 stay unresolved when the LLM blamed B-110?” The source label distinguishes a live Cognee Cloud lookup from the [saved project export](crusttrace_project.md). The export works without a cloud key. The app still uses its configured model to answer.

For live lookup, set `CRUSTTRACE_BUILD_COGNEE_URL` to the tenant HTTPS base URL and supply `CRUSTTRACE_BUILD_COGNEE_KEY` through the server's secret configuration. Restart the app. Only Ask the Build sends the question to the cloud recall endpoint, scoped to `crusttrace_project`. If the lookup fails or returns no matching records, the app uses the export. The export does not refresh automatically.

Keep the export under `docs/`, outside the local data loader. Never load it into the operations graph. Local Entire checkpoint excerpts can appear alongside the project record, with their own source labels.

## Reproduce the comparison

With the seeded Cognee graph loaded, run these commands one at a time in the worktree. Both use the same settings and store.

```sh
.venv/bin/python -m crusttrace.eval --mode llm_only
.venv/bin/python -m crusttrace.eval --mode control_diff
.venv/bin/python -m crusttrace.eval --no-memory
.venv/bin/python -m crusttrace.eval --no-owner-memory
```

The evaluator writes scenario rows and timings to Git-ignored files in `eval/`. The comparison uses `results_llm_only.json` and `results_control_diff.json`. The ablations use `results_control_diff_nomemory.json` and `results_control_diff_noownermemory.json`.
