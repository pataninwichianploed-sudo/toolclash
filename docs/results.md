# Results (December 2026)

All tests were run by hand in the consumer chat apps (ChatGPT, Gemini, Claude), pasting a prompt pack and saving the
answers as JSON lines. Small samples: read the numbers as a direction, not a benchmark.

## 1. Static score vs retrieval (3 famous APIs)

BM25 tool retrieval over the whole spec, 20 tasks per API (`toolclash test run`).

| API | Operations | toolclash static score | top-1 | top-5 |
|---|---|---|---|---|
| Stripe | 612 | 83 | 25% | 65% |
| OpenAI | 421 | 81 | 15% | 50% |
| GitHub | 1,294 | 87 | 10% | 30% |

The static score ranked GitHub best, but retrieval ranked it worst: size matters, and a static lint does not see it.
Example: "Open a bug report in octo/app" found `issues/create` only at rank 1,031 because its description never says
"bug" or "report".

## 2. Big models with real tool names: ~100%

Given the full list of operations (id + summary) for OpenAI, Stripe and GitHub, ChatGPT, Gemini and Claude picked the
right operation for 20/20 tasks on every API. Likely memorized. This test cannot tell good docs from bad ones on famous
APIs, so the next tests hide the names and mix in less-known APIs.

## 3. Hidden names, 4 APIs merged (1,618 tools, 65 tasks)

GitHub + Bungie.net + Codat (accounting) + ConfigCat, tool ids replaced with random 6-character codes, order shuffled
(seed 7). The model sees only the descriptions, like an agent wired to several MCP servers.

First run: ChatGPT 62/65, Gemini 61/65, Claude 61/65. Every miss came from one of three causes, and all three vendors
missed the same ones:

1. **Identical descriptions in one API**: Bungie `ApproveAllPending` and `ApprovePendingForList` share one description.
2. **Near-duplicate operations in one API**: GitHub repository secrets vs environment/Codespaces secrets.
3. **Same action in two APIs**: "get me" or "remove a member" exist in both ConfigCat and GitHub.

## 4. Rewrite the colliding descriptions, then test again (3 runs per model)

| Condition | ChatGPT | Claude | Gemini | Total (585) |
|---|---|---|---|---|
| Original specs | 62, 59, 62 | 61, 61, 61 | 61, 62, 62 | 551 (94.2%) |
| Fixed (differentiator first) | 63, 62, 61 | 63, 63, 63 | 63, 63, 63 | 564 (96.4%) |

| Miss cause | Before | After |
|---|---|---|
| Clash inside one API | 18 / 18 | 2 / 18 |
| Clash between two APIs | 13 / 18 | 15 / 18 |

- An earlier rewrite that put the original text first and the differentiator last helped much less: lead with the
  difference.
- Cross-API clashes did not improve; the task itself does not say which system is meant. `toolclash` reports them as
  warnings instead of rewriting.

## 5. The packaged tool (`toolclash fix`, fix-min high)

512 of 1,618 operations rewritten. Critical in-API clash pairs 60 → 0; all clash pairs 945 → 780; 8 cross-API warnings.
BM25 top-1 retrieval did not change (29.2%): the rewrite helps a model choose between near neighbours, not a keyword
retriever find a tool. ChatGPT on the resulting pack: 62, 62, 59 out of 65, no gain over section 4; most remaining
errors were mistyped codes.

## Limits

65 tasks written by us; 3 runs per model; chat apps, not APIs (model versions not pinned); ±2 answers of run-to-run
noise. Specs are public versions downloaded in December 2026 (`scripts/fetch_specs.sh`).
