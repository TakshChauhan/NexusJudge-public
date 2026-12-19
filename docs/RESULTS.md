# Results: the recorded evaluation (November 2026)

The headline tables, their conventions and the reproduction steps are in the [README](../README.md). This page adds
the paired comparison, the LLM-only finds and how the run went. Every table here comes from `python -m nexus.analyze
results/m3b-rows`, except the re-verification table and the list of finds.

## What ran

- **Model:** `gemini-3.5-flash-lite` through the Gemini API's free tier, `thinkingLevel: MEDIUM`, no sampling
  parameters, $0. 765 requests between 2026-11-07 and 2026-11-09.
- **Corpus:** 76 wrong submissions in 17 problems: 39 Claude-written (shipped here), 15 from Codeflaws and 22 from
  CodeHacks ([not shipped](DATASETS.md)).
- **Runs:** 1,292 = 1,140 stress (76 bugs × 3 arms × 5 seeds) + 152 LLM (76 bugs × 2 arms × 1 run), at one commit of
  the private repository.
- **Caps per run:** stress 1,000 executions (random-max: 20). LLM 15 search calls with at most 8 candidates each, so at
  most 120 executions, plus one explanation call.

## Paired comparison, per bug

Best stress arm (most bugs found out of sample): **random-mixed**. Exact two-sided McNemar test on the discordant
bugs. Stress is scored on seeds 1–4 only, because seed 0 set the labels. Bugs cluster within problems, so these
p-values are optimistic.

| LLM arm | vs | bugs | both | LLM only | stress only | neither | McNemar p |
|---|---|---|---|---|---|---|---|
| llm-direct | random-mixed, seeds 1–4 | 76 | 46 | 9 | 1 | 20 | 0.0215 |
| llm-direct | random-mixed, seed 1 only (one try each) | 76 | 46 | 9 | 1 | 20 | 0.0215 |
| llm-direct | stress union, seeds 1–4 | 76 | 50 | 5 | 7 | 14 | 0.774 |
| llm-direct | random-mixed, seeds 1–4; human bugs | 37 | 26 | 6 | 1 | 4 | 0.125 |
| llm-direct | random-mixed, seeds 1–4; Claude-written | 39 | 20 | 3 | 0 | 16 | 0.25 |
| llm-direct | stress union, seeds 1–4; human bugs | 37 | 30 | 2 | 1 | 4 | 1 |
| llm-direct | stress union, seeds 1–4; Claude-written | 39 | 20 | 3 | 6 | 10 | 0.508 |
| llm-params | random-mixed, seeds 1–4 | 76 | 47 | 23 | 0 | 6 | 2.38e-07 |
| llm-params | random-mixed, seed 1 only (one try each) | 76 | 47 | 23 | 0 | 6 | 2.38e-07 |
| llm-params | stress union, seeds 1–4 | 76 | 57 | 13 | 0 | 6 | 0.000244 |
| llm-params | random-mixed, seeds 1–4; human bugs | 37 | 27 | 6 | 0 | 4 | 0.0312 |
| llm-params | random-mixed, seeds 1–4; Claude-written | 39 | 20 | 17 | 0 | 2 | 1.53e-05 |
| llm-params | stress union, seeds 1–4; human bugs | 37 | 31 | 2 | 0 | 4 | 0.5 |
| llm-params | stress union, seeds 1–4; Claude-written | 39 | 26 | 11 | 0 | 2 | 0.000977 |

- **All 76 bugs:** llm-params found 13 bugs that no stress arm found, and stress found none that llm-params missed.
- **That gap comes from the Claude-written bugs** (11 of the 13), many of them designed to be hard for stress.
- **On the 37 human bugs, the less biased measure, a difference isn't established:** 2 against 0 for llm-params, 2
  against 1 for llm-direct.
- **llm-direct against the stress union:** no difference established.

## Minimized input against the human hack (CodeHacks bugs, found runs)

| arm | found runs | median minimized bytes | median hack bytes (same runs) | median minimized / hack |
|---|---|---|---|---|
| random-tiny | 46 | 8 | 16 | 1 |
| random-mixed | 46 | 8 | 16 | 1 |
| random-max | 26 | 11 | 14 | 0.909 |
| llm-direct | 17 | 12 | 15 | 0.857 |
| llm-params | 18 | 11.5 | 15.5 | 0.929 |

## Re-verification

Every finding was checked again from scratch: fresh compile, fresh reference output.

| arm | findings | still failing, same verdict | verdict flips | false positives | unstable shrinks |
|---|---|---|---|---|---|
| random-tiny | 206 | 206 | 0 | 0 | 0 |
| random-mixed | 230 | 230 | 0 | 0 | 1 |
| random-max | 183 | 183 | 0 | 0 | 0 |
| llm-direct | 55 | 55 | 0 | 0 | 0 |
| llm-params | 70 | 70 | 0 | 0 | 0 |
| **all** | **744** | **744** | **0** | **0** | **1** |

This table is from a separate re-verification pass in the private archive. The check at the end of the recorded run
itself marked one finding as a verdict flip: `inversions/bit_no_compress`, an out-of-bounds access whose verdict can
change between runs. It still failed, so it wasn't a false positive. The unstable shrink is the same bug.

## The 13 bugs only the LLM found

Found by an LLM arm and by no stress arm on seeds 1–4.

**Two human bugs** (described in our own words; their programs aren't shipped):
- **Codeforces 40-B, submission 179518:** a search loop stops at a fixed bound of 2,000, too small for legal larger
  inputs. Both LLM arms found it.
- **Codeforces 806-A, submission 26935629:** a binary search starts from an upper bound that is too small for some valid
  answers. Both LLM arms found it.

Neither input equals the published hack, but both share its shape. That fits ordinary boundary reasoning, and it
doesn't rule out recall.

**Eleven Claude-written bugs,** all in `problems/`, with their recorded inputs and the model's explanations in the replay
bundle (`run/findings.jsonl`):

| bug | found by | verdict | what it takes |
|---|---|---|---|
| lis / inf_sentinel | both arms | WA | a value equal to the 10^9 "infinity" |
| lis / neg_sentinel | both arms | WA | a value equal to the −10^9 sentinel |
| lower_bound / x_min_sentinel | both arms | WA | a query equal to the −10^9 guard |
| lis / linear_tails_tle | llm-params | TLE | a long increasing array, n = 200,000 |
| lower_bound / dup_walk_tle | llm-params | TLE | 200,000 equal values and 200,000 queries |
| maxsub / hybrid_all_negative | llm-params | WA | all values negative, n above 3,000 |
| maxsub / hybrid_skip_last | llm-params | WA | n above 3,000 with the best sum at the end |
| merge_intervals / out_buffer | llm-params | WA | more than 2 MiB of output |
| pairs_sum_k / count_int | llm-params | WA | more than 2^31 pairs |
| pairs_sum_k / count_mult_int | llm-params | WA | one value at least 46,342 times |
| pairs_sum_k / run_quadratic | llm-params | TLE | 200,000 equal values |

## Operational notes

- **Bad replies:** 25.4% of llm-direct's search calls and 13.3% of llm-params' returned unusable output (invalid JSON, an
  extra key, an empty or truncated reply). They cost a call and ran nothing.
- **Quota:** one daily and one per-minute rate limit, two server errors and eight connection errors. All were recovered by
  waiting, retrying or resuming, and no run was lost.
- **A parser bug was fixed between the pilot and the full run:** usable answers with text around them had been rejected. The
  seven affected runs were sent again; the prompt wasn't changed.

The threats to validity are in the [README](../README.md#limitations-and-threats-to-validity).
