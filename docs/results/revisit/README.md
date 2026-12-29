# Repeat lookups with Browser Use, agent-browser and PageReflex

**On 18 return visits, agent-browser with PageReflex asked Codex to plan 3 times. The same driver with a fresh planning request on each visit asked 18 times.** Both returned 18 correct answers. Mean model usage fell from 5,738 to 943 tokens per lookup, counting cached input. Including the first visit to each site, total usage fell by 62.8%.

This experiment measures a reuse policy in a controlled Python harness. The harness asked Codex to plan every Browser Use and agent-browser baseline task. Both PageReflex configurations first tried to match a verified action and called Codex on a miss. Each configuration could refer to its own most recent successful actions. The comparison leaves tool-specific replay scripts and hosted agents untested.

## Results from 27 December 2026

Each configuration ran the same 24 public lookups across six sites. Every run used a fresh browser profile. A correct result required HTTP 200 responses from the index and detail page, the expected final URL and the expected field value. All 96 trials passed.

| Visits | Browser configuration | Correct | Codex calls | Total tokens | Tokens / lookup | Mean time | Median time |
|---|---|---:|---:|---:|---:|---:|---:|
| First | Browser Use | 6/6 | 6 | 34,129 | 5,688 | 6.09 s | 6.10 s |
| First | agent-browser | 6/6 | 6 | 34,129 | 5,688 | 6.11 s | 5.87 s |
| First | agent-browser + PageReflex | 6/6 | 6 | 34,129 | 5,688 | 5.87 s | 5.47 s |
| First | PageReflex direct¹ | 6/6 | 6 | 34,115 | 5,686 | 6.28 s | 6.32 s |
| Repeat | Browser Use | 18/18 | 18 | 103,291 | 5,738 | 7.66 s | 6.26 s |
| Repeat | agent-browser | 18/18 | 18 | 103,291 | 5,738 | 9.07 s | 6.26 s |
| Repeat | agent-browser + PageReflex | 18/18 | **3** | 16,972 | **943** | 3.36 s | 2.70 s |
| Repeat | PageReflex direct¹ | 18/18 | **3** | 16,978 | **943** | 3.60 s | 2.91 s |
| All | Browser Use | 24/24 | 24 | 137,420 | 5,726 | 7.27 s | 6.24 s |
| All | agent-browser | 24/24 | 24 | 137,420 | 5,726 | 8.33 s | 6.14 s |
| All | agent-browser + PageReflex | 24/24 | 9 | 51,101 | 2,129 | 3.99 s | 3.25 s |
| All | PageReflex direct¹ | 24/24 | 9 | 51,093 | 2,129 | 4.27 s | 3.77 s |

¹ The direct configuration used a later batch and a different Playwright version. It tested whether the same reuse policy worked without either external browser CLI. The timing differences between batches cannot isolate driver speed.

## What happened on a repeat visit?

When the query changed from 2020 to 2021, the Nobel Prize site's link label changed only in the year. The harness could bind the new year, open the matching live page and read the new winners. On MDN, **201 Created** became **307 Temporary Redirect**. Both the number and the rest of the label changed. The saved method stopped matching, so Codex planned again. All three follow-up MDN queries needed that fallback.

| Site | First input | Repeat inputs | Requested field | Reused per PageReflex configuration |
|---|---|---|---|---:|
| [Nobel Prize](https://www.nobelprize.org/prizes/lists/all-nobel-prizes-in-physics/) | 2020 | 2021, 2022, 2023 | Physics laureates | 3/3 |
| [Python](https://www.python.org/downloads/) | 3.12.4 | 3.12.5, 3.12.6, 3.12.7 | Release date | 3/3 |
| [PEP index](https://peps.python.org/) | 484 | 570, 615, 680 | Creation date | 3/3 |
| [SQLite](https://sqlite.org/chronology.html) | 3.42.0 | 3.43.0, 3.44.0, 3.45.0 | Release date | 3/3 |
| [Django](https://docs.djangoproject.com/en/5.2/releases/) | 5.0.4 | 5.0.5, 5.0.6, 5.0.7 | Release date | 3/3 |
| [MDN](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status) | 201 | 307, 418, 503 | Full status heading | 0/3 |

## How the comparison worked

- **Shared setup.** A site-specific index selector, allowed link patterns and a fixed set of field readers were supplied for all four configurations. Only authorized HTML documents were requested. Each trial opened the live index and a fresh detail page. Candidate list fingerprints matched across configurations on all 24 tasks. When consulted, Codex picked a link and a field. The answer key was reserved for scoring.
- **What PageReflex contributed.** Both configurations used [Python Walk at fcd8d4a](https://github.com/Longbao521/pagereflex/blob/fcd8d4ae4a74fc8b1578faaedbf1beb5ab4f57f9/pagereflex/paths.py). The adapter replaced a single occurrence of the known input in the chosen link label with a placeholder. Reuse required unique live matches for both the parameterized link and the field. Successful steps stayed in memory for that site and task. The benchmark did not use cross-site transfer.
- **Versions.** Browser Use CLI 1.0.12, agent-browser 0.45.1 and agent-browser with PageReflex rotated order in the original batch using Python Playwright 1.66.1. The later direct batch used the development `0.1.0-dev.1` browser driver through `visit(cdp)` with Node Playwright 1.62.1. Both batches used Chrome for Testing 151.0.7922.34 and Codex CLI 0.180.0-alpha.5.1 with `gpt-6.2-sol` at low reasoning effort.
- **Metering.** Tokens count input plus output from Codex usage receipts. Cached input is already included. A task with no planner request contributes zero model tokens. The harness counted retry notifications separately from planner calls. The Browser Use baseline had one retry notification and the agent-browser baseline had two. Time includes browser setup, network requests, model waits, verification and cleanup. The shared planner's initial startup and preparation of reference answers are excluded.
- **Limits.** One task type per site, four inputs per type and no free-form exploration. Model caching, network conditions and the chosen request policy affect these results. They cannot establish general product rankings, monetary savings, or the performance of the current standalone CLI on arbitrary sites. [New-site navigation](../transfer-2026-12-28.md) was a separate experiment.

## Check the numbers offline

From the repository root, run the following command with Python 3.10 or newer. It uses the standard library and requires no network, model or browser.

```sh
python3 -B docs/results/revisit/score.py
```

[score.py](score.py) checks that [trials.csv](trials.csv) has one row per configuration, site and visit, checks the recorded HTTP statuses, compares final URLs and answers with [gold.json](gold.json), and recomputes the table. The arm codes are `bu` (Browser Use), `ab` (agent-browser), `pr` (agent-browser + PageReflex) and `direct` (PageReflex direct). The first visit uses an empty history. Visits 2–4 use new inputs.

This compact export supports arithmetic and answer checks. It omits page bodies, raw model prompts and browser profiles. It cannot independently establish the historical contents of a live page.
