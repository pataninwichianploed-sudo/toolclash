# toolclash

**Find the API operations (and tools) an AI agent will confuse, and rewrite their descriptions so it stops confusing them.**

When an agent has hundreds of tools, most wrong calls are not "the model is dumb". They come from two tools whose
names and descriptions say almost the same thing. `toolclash` finds those pairs, inside one OpenAPI spec and across
several, rewrites the descriptions so the difference comes first, and tells you which clashes cannot be fixed in a spec
at all.

- Python 3.10+, standard library only (`PyYAML` optional for YAML specs)
- Runs locally. Nothing is sent anywhere. No LLM or API key needed.
- MIT license

## Does it work? (behavioral test)

We gave three chat models a catalog of **1,618 tools** (GitHub + Bungie + Codat + ConfigCat OpenAPI specs merged, tool
names hidden behind random codes so the model must read the descriptions) and **65 tasks**, and asked for the right tool
for each task. 3 runs per model, before and after rewriting the colliding descriptions.

| | Before | After fix |
|---|---|---|
| Correct picks, all models (585 answers) | 551 (94.2%) | 564 (96.4%) |
| Misses caused by a clash **inside one API** | 18 / 18 | **2 / 18** |
| Misses caused by a clash **between two APIs** | 13 / 18 | 15 / 18 |

| Model (chat app, Dec 2026) | Before | After |
|---|---|---|
| ChatGPT | 183/195 | 186/195 |
| Claude | 183/195 | 189/195 |
| Gemini | 185/195 | 189/195 |

What this says, and what it doesn't:

- Every miss in the "before" runs traced back to a documentation clash (identical descriptions, near-duplicate
  operations, or the same action in two APIs). The same misses appeared for all three vendors.
- Rewriting descriptions fixes clashes inside one API. It does **not** fix clashes between two APIs (e.g. "remove a
  member" in ConfigCat vs GitHub): the task itself is ambiguous. `toolclash` reports those as warnings; the fix is on the
  agent side (namespace the tools, or have the agent ask which system is meant).
- It is a small test (65 tasks, 3 runs, chat apps, ±2 answers of noise per run). On famous APIs alone, with real tool
  names, models scored ~100% (they have likely memorized them), so the effect shows up on large mixed catalogs.
- Details and raw numbers: [docs/results.md](docs/results.md).

## Quick start

```sh
pip install git+https://github.com/pataninwichianploed-sudo/toolclash   # or: clone and run python -m toolclash
toolclash fix my-api.json::mine other-api.yaml::other --out toolclash-out --lang en
```

This writes to `toolclash-out/`:

| File | What it is |
|---|---|
| `report.md` | before/after: static score, clash pairs by severity, BM25 retrieval, cross-API warnings |
| `<name>.fixed.json` | your spec with the colliding summaries/descriptions rewritten |
| `fixes.json` | only the changes, `{api: {operationId: {summary, description}}}`, to review or apply yourself |
| `pack.before.md` / `pack.after.md` | optional (`--tasks name=tasks.json`): hidden-name prompt packs to test any chat LLM yourself |

Other commands:

```sh
toolclash collisions a.json::a b.yaml::b --top 30     # just list confusable pairs
toolclash score a.json                                 # static agent-readiness score (0-100)
toolclash test multiscore pack.after.md.key.json answers.jsonl   # score an LLM's answers to a pack
```

### MCP servers

Every command also reads MCP tools: save a server's `tools/list` result as JSON (`{"tools": [...]}`, a JSON-RPC
response, or a bare list), or point at a directory of one-tool JSON files such as a server's tool snapshots.
Tool name becomes the id, `title` (or `annotations.title`) the summary, `description` the description.

```sh
toolclash collisions my-server-tools.json::mine other-server/__toolsnaps__::other
```

### What counts as a clash

| Kind | Example | Severity |
|---|---|---|
| Identical summary+description | `ApproveAllPending` vs `ApprovePendingForList` with the same text | critical |
| Same title, different description | two "Get a repository secret" operations | high |
| Near-duplicate text (TF-IDF ≥ 0.8) | repo secret vs environment secret | high / medium |
| Same action + object across APIs (with synonyms) | "get me" in two APIs | critical / medium (warning) |

### How the fix is written

The differentiator goes **first**, then the original text, because models and retrievers weigh the start of a title most:

```
summary:     "Approve Pending For List: Approve all pending ..."
description: "Operation: Approve Pending For List. This is not 'Approve All Pending' (this one: path .../{list}). ..."
```

Review `fixes.json` before you ship it. The rewrite is mechanical; a human sentence is better.

## Try the numbers yourself

```sh
./scripts/fetch_specs.sh           # downloads the six public specs into ./specs (not included here)
toolclash fix specs/github.json::github specs/bungie.yaml::bungie specs/codat.yaml::codat \
  specs/configcat.yaml::configcat --tasks github=tasks/github.tasks.json --tasks bungie=tasks/bungie.tasks.json \
  --tasks codat=tasks/codat.tasks.json --tasks configcat=tasks/configcat.tasks.json --lang en
```

Paste `pack.before.md` and `pack.after.md` into any chat model, save its JSON-lines answers, and score them with
`toolclash test multiscore`.

## Status

v0.1, early. Known gaps: cross-API clashes are warnings only, the rewrite is template-based. Issues and PRs welcome.

## ภาษาไทย (สรุปสั้น)

`toolclash` หา operation ใน OpenAPI ที่ AI agent น่าจะ "สับสน" กัน (ชื่อหรือคำอธิบายแทบเหมือนกัน ทั้งใน API เดียวกันและข้าม API)
แล้วเขียนคำอธิบายใหม่ให้จุดต่างขึ้นต้น ในการทดสอบกับ 1,618 tools และ 65 งาน (ChatGPT, Claude, Gemini คนละ 3 รอบ)
ความผิดพลาดจากการชนกันภายใน API ลดจาก 18/18 เหลือ 2/18 และความถูกต้องรวมขึ้นจาก 94.2% เป็น 96.4%
ส่วนการชนกันข้าม API แก้ใน spec ไม่ได้ เครื่องมือจะแจ้งเตือนให้ตั้ง namespace หรือให้ agent ถามกลับแทน
ใช้แค่ Python มาตรฐาน ทำงานบนเครื่องอย่างเดียว ไม่ส่งข้อมูลออก
