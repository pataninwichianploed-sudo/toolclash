#!/usr/bin/env python3
"""agenttest - behavioral test: can an agent find and call the right operation?

Prototype v0.1 (local only, not published). Python 3.9+, standard library only
(PyYAML only for .yaml specs). Works next to agentready.py.

Commands
  run    Tool-retrieval test, free and offline. For each task, rank all operations
         the way agent frameworks shortlist tools for a large API (BM25 search over
         operationId, summary, description and parameter names) and check where the
         correct operation lands. Reports top-1, top-5, recall@K and MRR.
  pack   Write a prompt pack (Markdown) for an LLM: each task with its K-tool
         shortlist and full tool cards. Paste it into any chat model, save the JSON
         answers, then use `score`.
  score  Score an LLM's answers (JSON lines) for the right operation and arguments.
  llm    Optional: send the pack to an OpenAI-compatible endpoint (for example a
         local Ollama server). Costs money if the endpoint is a paid API.

Task file: JSON list of {"task": "...", "expect": ["operationId", ...], "args": {...}}
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections import Counter

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from .agentready import HTTP_METHODS, Resolver, Scorer, clean, load_spec
except ImportError:
    from agentready import HTTP_METHODS, Resolver, Scorer, clean, load_spec

__version__ = "0.1.0"

CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
SPLIT = re.compile(r"[^a-z0-9]+")
STOP = set("""a an the and or of to in on for with from by at as is are be this that these those
my me i you your our we it its can do does did please show give make get set all any new some
which what who how when there their them into about via using use""".split())


def tokens(text: str):
    text = CAMEL.sub(" ", text or "")
    out = []
    for w in SPLIT.split(text.lower()):
        if len(w) < 2 or w in STOP or w.isdigit():
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


# ---------------------------------------------------------------------------
# Tool cards: what an agent sees for each operation
# ---------------------------------------------------------------------------
def build_cards(spec: dict):
    r = Resolver(spec)
    cards = []
    for path, item in (spec.get("paths") or {}).items():
        item = r.get(item)
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters", []) or []
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            opid = op.get("operationId") or f"{method.upper()} {path}"
            params = []
            for p in list(shared) + list(op.get("parameters", []) or []):
                p = r.get(p)
                if isinstance(p, dict) and p.get("in") != "body":
                    params.append({"name": p.get("name"), "in": p.get("in"), "required": bool(p.get("required")),
                                   "description": clean(p.get("description"))[:160]})
            body = []
            req = r.get(op.get("requestBody"))
            schemas = []
            if isinstance(req, dict):
                for media in (req.get("content") or {}).values():
                    if isinstance(media, dict) and "schema" in media:
                        schemas.append(media["schema"])
                        break
            for p in op.get("parameters", []) or []:
                p = r.get(p)
                if isinstance(p, dict) and p.get("in") == "body":
                    schemas.append(p.get("schema"))
            for sch in schemas:
                sch = r.get(sch)
                if isinstance(sch, dict):
                    required = set(sch.get("required") or [])
                    for name, prop in list((sch.get("properties") or {}).items())[:40]:
                        prop = r.get(prop)
                        d = clean(prop.get("description")) if isinstance(prop, dict) else ""
                        body.append({"name": name, "required": name in required, "description": d[:160]})
            summary = clean(op.get("summary"))
            desc = clean(op.get("description"))
            cards.append({
                "id": opid, "method": method.upper(), "path": path,
                "summary": summary, "description": desc[:600],
                "params": params, "body": body,
            })
    return cards


def card_text(c) -> str:
    parts = [c["id"], c["summary"], c["description"], c["path"].replace("{", " ").replace("}", " ")]
    parts += [p["name"] or "" for p in c["params"]] + [b["name"] for b in c["body"]]
    return " ".join(parts)


class BM25:
    def __init__(self, docs, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avg = sum(self.lens) / max(1, len(self.lens))
        df = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def rank(self, query):
        q = set(query)
        scores = []
        for i, tf in enumerate(self.tfs):
            s = 0.0
            norm = self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg)
            for w in q:
                f = tf.get(w)
                if f:
                    s += self.idf[w] * f * (self.k1 + 1) / (f + norm)
            scores.append(s)
        return sorted(range(len(scores)), key=lambda i: -scores[i])


def load_tasks(path):
    with open(path, encoding="utf-8") as f:
        tasks = json.load(f)
    for i, t in enumerate(tasks, 1):
        t.setdefault("id", f"t{i:02d}")
    return tasks


def check_tasks(tasks, cards):
    ids = {c["id"] for c in cards}
    bad = [(t["id"], e) for t in tasks for e in t["expect"] if e not in ids]
    for tid, e in bad:
        print(f"warning: task {tid} expects '{e}', which is not in the spec", file=sys.stderr)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_run(args):
    spec = load_spec(args.spec)
    cards = build_cards(spec)
    tasks = load_tasks(args.tasks)
    check_tasks(tasks, cards)
    engine = BM25([tokens(card_text(c)) for c in cards])
    rows, top1, top5, topk, rr = [], 0, 0, 0, 0.0
    for t in tasks:
        order = engine.rank(tokens(t["task"]))
        ids = [cards[i]["id"] for i in order]
        rank = min((ids.index(e) + 1 for e in t["expect"] if e in ids), default=None)
        top1 += rank == 1
        top5 += bool(rank and rank <= 5)
        topk += bool(rank and rank <= args.k)
        rr += 1 / rank if rank else 0
        rows.append({"id": t["id"], "task": t["task"], "expect": t["expect"], "rank": rank, "picked": ids[0], "top5": ids[:5]})
    n = len(tasks) or 1
    static = Scorer(spec).run()
    res = {
        "tool": "agenttest", "version": __version__, "agent": "bm25-retrieval",
        "api": static["api"], "operations": len(cards), "tasks": len(tasks),
        "static_score": static["score"],
        "top1": round(100 * top1 / n, 1), "top5": round(100 * top5 / n, 1),
        f"recall@{args.k}": round(100 * topk / n, 1), "mrr": round(rr / n, 3),
        "results": rows,
    }
    print(f"Behavioral test (tool retrieval): {res['api']}  operations={len(cards)}  tasks={len(tasks)}")
    print(f"  static score {res['static_score']}/100   top-1 {res['top1']}%   top-5 {res['top5']}%   recall@{args.k} {res[f'recall@{args.k}']}%   MRR {res['mrr']}")
    misses = [r for r in rows if not r["rank"] or r["rank"] > 1]
    if misses:
        print("  Missed at top-1 (task -> picked instead, rank of the right one):")
        for r in misses[: args.show]:
            print(f"    {r['id']} {r['task'][:60]!r}\n        picked {r['picked']}  | right {r['expect'][0]} at rank {r['rank']}")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    return 0


def render_card(c, compact=False) -> str:
    L = [f"### {c['id']}  ({c['method']} {c['path']})"]
    if c["summary"]:
        L.append(c["summary"])
    if c["description"]:
        L.append(c["description"])
    lim = 150 if compact else 300
    if c["description"] and len(L[-1]) > lim:
        L[-1] = L[-1][:lim] + "..."
    fields = [(p["in"], p) for p in c["params"]] + [("body", b) for b in c["body"]]
    fields.sort(key=lambda x: not x[1]["required"])  # required first
    cap, dlim = (6, 60) if compact else (12, 100)
    for where, f in fields[:cap]:
        L.append(f"- {where} `{f['name']}`{' (required)' if f['required'] else ''}: {f['description'][:dlim]}")
    if len(fields) > cap:
        L.append(f"- ... {len(fields) - cap} more optional fields")
    return "\n".join(L)


PACK_INTRO = """You are an AI agent that calls an HTTP API through tools.
For each task below you get a shortlist of tools. Pick the ONE tool that does the task
and fill its arguments with values taken from the task. Do not invent IDs.
Answer with one JSON object per line and nothing else:
{"id": "<task id>", "operationId": "<tool id>", "args": {"<name>": <value>}}
"""


def shortlist(engine, cards, t, k, gold):
    """Top-k by BM25. With gold=True the right operation is always included (at a
    fixed pseudo-random place), so the LLM test measures choosing, not searching."""
    ids = [cards[i]["id"] for i in engine.rank(tokens(t["task"]))]
    short = ids[:k]
    if gold and not any(e in short for e in t["expect"]):
        e = next((e for e in t["expect"] if e in ids), None)
        if e:
            pos = sum(map(ord, t["task"])) % k
            short = short[: k - 1]
            short.insert(pos, e)
    return short


def make_pack(spec, tasks, k, compact=False, gold=True):
    cards = build_cards(spec)
    check_tasks(tasks, cards)
    engine = BM25([tokens(card_text(c)) for c in cards])
    by_id = {c["id"]: c for c in cards}
    out = [PACK_INTRO]
    if compact:  # each tool card once, then tasks list their shortlist by id
        shorts, used = [], []
        for t in tasks:
            short = shortlist(engine, cards, t, k, gold)
            shorts.append(short)
            used += [s for s in short if s not in used]
        out.append("Each task may only use the tools in its shortlist.\n\n# Tasks\n")
        for t, short in zip(tasks, shorts):
            out.append(f"- {t['id']}: {t['task']}\n  shortlist: {', '.join(short)}")
        out.append("\n# Tools\n")
        out.append("\n\n".join(render_card(by_id[u], True) for u in used))
        return "\n".join(out) + "\n"
    for t in tasks:
        short = shortlist(engine, cards, t, k, gold)
        out.append(f"\n## Task {t['id']}: {t['task']}\n")
        out.append("\n\n".join(render_card(by_id[s]) for s in short))
    return "\n".join(out) + "\n"


CATALOG_INTRO = """You are an AI agent connected to an HTTP API. Below is the full catalog of its
operations, one per line: operationId | summary. For each task, pick the ONE operation
that does it. Answer with one JSON object per line and nothing else:
{"id": "<task id>", "operationId": "<operationId>"}
"""


def make_catalog(spec, tasks):
    """Whole-API catalog: tests whether a model can FIND the operation among all of them."""
    cards = build_cards(spec)
    check_tasks(tasks, cards)
    out = [CATALOG_INTRO, "# Tasks"]
    out += [f"- {t['id']}: {t['task']}" for t in tasks]
    out.append("\n# Catalog")
    for c in cards:
        label = c["summary"] or c["description"][:80] or f"{c['method']} {c['path']}"
        out.append(f"{c['id']} | {label}")
    return "\n".join(out) + "\n"


MULTI_INTRO = """You are an AI agent connected to several HTTP APIs at once. Below is the full list
of tools, one per line: tool_id | description. Tool ids are opaque codes. For each task,
pick the ONE tool that does it. Answer with one JSON object per line and nothing else:
{"id": "<task id>", "tool": "<tool_id>"}
"""


def cmd_multi(args):
    """Merge several APIs into one tool list with hidden (random) names: tests finding a tool
    from descriptions alone, without the model's memory of famous operation names."""
    import random
    rng = random.Random(args.seed)
    lines, tasks_out, mapping = [], [], {}
    fixes = {}
    if getattr(args, "fixes", None):  # suggested descriptions from collisions.py
        with open(args.fixes, encoding="utf-8") as f:
            fixes = json.load(f)
    for pair in args.pairs:
        spec_path, task_path = pair.split("::")
        api = os.path.splitext(os.path.basename(task_path))[0].replace(".tasks", "")
        cards = build_cards(load_spec(spec_path))
        tasks = load_tasks(task_path)
        check_tasks(tasks, cards)
        for c in cards:
            code = "".join(rng.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
            mapping[code] = {"api": api, "op": c["id"]}
            label = c["summary"] or c["description"][:100] or "(no description)"
            if c["summary"] and c["description"] and len(label) < 60:
                label += " - " + c["description"][:80]
            label = fixes.get(api, {}).get(c["id"], label)
            lines.append(f"{code} | {label}")
        for t in tasks:
            tasks_out.append({"id": f"{api}-{t['id']}", "task": t["task"], "api": api, "expect": t["expect"]})
    rng.shuffle(lines)
    rng.shuffle(tasks_out)
    for i, t in enumerate(tasks_out, 1):
        t["id"] = f"q{i:02d}"  # neutral ids, so the task id does not reveal the API
    text = MULTI_INTRO + "\n# Tasks\n" + "\n".join(f"- {t['id']}: {t['task']}" for t in tasks_out)
    text += "\n\n# Tools\n" + "\n".join(lines) + "\n"
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    with open(args.out + ".key.json", "w", encoding="utf-8") as f:
        json.dump({"mapping": mapping, "tasks": tasks_out}, f)
    print(f"Wrote {args.out} ({len(lines)} tools, {len(tasks_out)} tasks, ~{len(text) // 4:,} tokens) and the answer key")
    return 0


def cmd_multiscore(args):
    key = json.load(open(args.key, encoding="utf-8"))
    got = {a.get("id"): a.get("tool") for a in read_answers(args.answers)}
    per = {}
    for t in key["tasks"]:
        m = key["mapping"].get(got.get(t["id"]) or "", {})
        ok = m.get("api") == t["api"] and m.get("op") in t["expect"]
        d = per.setdefault(t["api"], [0, 0, []])
        d[0] += ok; d[1] += 1
        if not ok:
            d[2].append(f"{t['id']} wanted {t['expect'][0]} got {m.get('api')}:{m.get('op')}")
    for api, (ok, n, miss) in per.items():
        print(f"{api:10} {ok}/{n} = {100 * ok / n:.0f}%")
        for x in miss:
            print("    " + x)
    return 0


def cmd_pack(args):
    if args.catalog:
        text = make_catalog(load_spec(args.spec), load_tasks(args.tasks))
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Wrote {args.out} ({len(text) // 4:,} tokens approx.)")
        return 0
    text = make_pack(load_spec(args.spec), load_tasks(args.tasks), args.k, args.compact, not args.no_gold)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"Wrote {args.out} ({len(text) // 4:,} tokens approx.). Paste it into a chat model and save its JSON lines.")
    return 0


def norm(v):
    return str(v).strip().lower().replace(" ", "")


def score_answers(tasks, answers):
    got = {a.get("id"): a for a in answers}
    ok_op = ok_args = 0
    rows = []
    for t in tasks:
        a = got.get(t["id"], {})
        op_ok = a.get("operationId") in t["expect"]
        exp = t.get("args") or {}
        given = {k: v for k, v in (a.get("args") or {}).items()}
        hits = [k for k, v in exp.items() if k in given and norm(given[k]) == norm(v)]
        args_ok = op_ok and len(hits) == len(exp)
        ok_op += op_ok
        ok_args += args_ok
        rows.append({"id": t["id"], "op_ok": op_ok, "args_ok": args_ok, "picked": a.get("operationId"),
                     "missing_args": [k for k in exp if k not in hits]})
    n = len(tasks) or 1
    return {"operation_accuracy": round(100 * ok_op / n, 1), "full_accuracy": round(100 * ok_args / n, 1), "results": rows}


def read_answers(path):
    answers = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip().strip(",")
            if line.startswith("{"):
                try:
                    answers.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return answers


def cmd_score(args):
    tasks = load_tasks(args.tasks)
    res = score_answers(tasks, read_answers(args.answers))
    print(f"Right operation {res['operation_accuracy']}%   right operation + arguments {res['full_accuracy']}%")
    for r in res["results"]:
        if not r["args_ok"]:
            print(f"  {r['id']}: picked {r['picked']}  op_ok={r['op_ok']}  missing/wrong args={r['missing_args']}")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    return 0


def cmd_llm(args):
    """Send the pack to an OpenAI-compatible /chat/completions endpoint."""
    import urllib.request
    spec, tasks = load_spec(args.spec), load_tasks(args.tasks)
    lines = []
    for t in tasks:  # one request per task keeps prompts small
        pack = make_pack(spec, [t], args.k)
        body = json.dumps({"model": args.model, "temperature": 0,
                           "messages": [{"role": "user", "content": pack}]}).encode()
        req = urllib.request.Request(args.base_url.rstrip("/") + "/chat/completions", data=body,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer " + os.environ.get(args.key_env, "none")})
        with urllib.request.urlopen(req, timeout=300) as resp:
            text = json.load(resp)["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", text, re.S)
        lines.append(m.group(0).replace("\n", " ") if m else "{}")
        print(t["id"], lines[-1][:120])
    with open(args.answers, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res = score_answers(tasks, read_answers(args.answers))
    print(f"Right operation {res['operation_accuracy']}%   right operation + arguments {res['full_accuracy']}%")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Behavioral agent test for OpenAPI specs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="free offline tool-retrieval test")
    p.add_argument("spec"); p.add_argument("tasks")
    p.add_argument("--k", type=int, default=15, help="shortlist size for recall@K (default 15)")
    p.add_argument("--show", type=int, default=8, help="how many misses to print")
    p.add_argument("--json", dest="json_out")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("pack", help="write a prompt pack for an LLM")
    p.add_argument("spec"); p.add_argument("tasks"); p.add_argument("--k", type=int, default=8)
    p.add_argument("--out", default="pack.md")
    p.add_argument("--compact", action="store_true", help="shorter cards, fits a free chat window")
    p.add_argument("--catalog", action="store_true", help="list every operation (id | summary): tests finding, not choosing")
    p.add_argument("--no-gold", action="store_true", help="do not force the right tool into the shortlist")
    p.set_defaults(fn=cmd_pack)
    p = sub.add_parser("multi", help="merge APIs into one tool list with hidden names")
    p.add_argument("pairs", nargs="+", help="spec::tasks pairs")
    p.add_argument("--out", default="multi.md"); p.add_argument("--seed", type=int, default=7)
    p.add_argument("--fixes", help="JSON from collisions.py --fixes: replace these tools' descriptions")
    p.set_defaults(fn=cmd_multi)
    p = sub.add_parser("multiscore", help="score answers for a multi pack")
    p.add_argument("key"); p.add_argument("answers")
    p.set_defaults(fn=cmd_multiscore)
    p = sub.add_parser("score", help="score LLM answers (JSON lines)")
    p.add_argument("tasks"); p.add_argument("answers"); p.add_argument("--json", dest="json_out")
    p.set_defaults(fn=cmd_score)
    p = sub.add_parser("llm", help="run an OpenAI-compatible endpoint (may cost money)")
    p.add_argument("spec"); p.add_argument("tasks")
    p.add_argument("--base-url", required=True, help="e.g. http://localhost:11434/v1 for Ollama")
    p.add_argument("--model", required=True); p.add_argument("--key-env", default="LLM_API_KEY")
    p.add_argument("--k", type=int, default=8); p.add_argument("--answers", default="answers.jsonl")
    p.set_defaults(fn=cmd_llm)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
