#!/usr/bin/env python3
"""agentfix.py - one command: check -> fix -> before/after report.

Finds API operations an AI agent is likely to confuse (collisions.py), rewrites the
descriptions of the ones that collide inside the same API so the difference comes first,
writes the fixed OpenAPI specs, and reports before/after numbers. Collisions between
different APIs cannot be fixed in one spec, so they become warnings for whoever wires
the agent (namespace the tools, or have the agent ask which system is meant).

Usage:
  python agentfix.py SPEC[::name] [SPEC[::name] ...] [--tasks name=TASKS.json ...]
                     [--out DIR] [--fix-min critical|high|medium] [--lang th|en]

Writes to DIR (default ./agentfix-out):
  <name>.fixed.json     the spec with rewritten summaries/descriptions
  fixes.json            {api: {operationId: {"summary": ..., "description": ...}}}
  report.md             before/after report (static score, collisions, retrieval, warnings)
  pack.before.md / pack.after.md (+ .key.json)  hidden-name prompt packs for a chat LLM,
                        only when --tasks is given; score answers with
                        `python agenttest.py multiscore pack.after.md.key.json answers.jsonl`
Standard library only (PyYAML optional, for YAML specs). Nothing is sent anywhere.
"""
import argparse
import copy
import json
import os
import sys
from collections import Counter, defaultdict
from types import SimpleNamespace

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from .agentready import HTTP_METHODS, Scorer, load_spec
except ImportError:
    from agentready import HTTP_METHODS, Scorer, load_spec
try:
    from . import agenttest
except ImportError:
    import agenttest
try:
    from . import collisions as col
except ImportError:
    import collisions as col

__version__ = "0.1.0"
RANK = {"critical": 3, "high": 2, "medium": 1}

T = {
    "en": {
        "title": "Agent-readiness fix report", "apis": "APIs", "tools": "operations",
        "static": "Static score (agentready)", "before": "Before", "after": "After",
        "coll": "Confusable pairs inside one API", "fixed": "Operations rewritten",
        "ret": "Tool retrieval (BM25, all APIs merged)", "cross": "Warnings: collisions across APIs",
        "cross_note": "These cannot be fixed inside one spec. When an agent loads these APIs together, "
                      "prefix each tool with its API name (for example `configcat_get_me`) and make the "
                      "agent ask which system is meant when the request does not say.",
        "examples": "Examples of rewritten operations", "packs": "Prompt packs for a chat LLM",
        "packs_note": "Paste each pack into a fresh chat, save the JSON lines, then score them with "
                      "`python agenttest.py multiscore <pack>.key.json <answers>.jsonl`.",
        "none": "none",
    },
    "th": {
        "title": "รายงานแก้สเปกให้ AI agent ใช้ง่าย", "apis": "API", "tools": "คำสั่ง",
        "static": "คะแนนสเปก (agentready)", "before": "ก่อนแก้", "after": "หลังแก้",
        "coll": "คู่คำสั่งที่น่าจะสับสนใน API เดียวกัน", "fixed": "จำนวนคำสั่งที่เขียนคำอธิบายใหม่",
        "ret": "การค้นหาเครื่องมือ (BM25 รวมทุก API)", "cross": "คำเตือน: คำสั่งชนกันข้าม API",
        "cross_note": "แก้ในสเปกเดียวไม่ได้ ถ้า agent โหลด API เหล่านี้พร้อมกัน ให้ใส่ชื่อระบบนำหน้าเครื่องมือ "
                      "(เช่น `configcat_get_me`) และให้ agent ถามกลับว่าหมายถึงระบบไหนเมื่อคำขอไม่ได้ระบุ",
        "examples": "ตัวอย่างคำสั่งที่เขียนใหม่", "packs": "ชุดทดสอบสำหรับแชต AI",
        "packs_note": "วางแต่ละชุดในแชตใหม่ เก็บคำตอบ JSON แล้วตรวจด้วย "
                      "`python agenttest.py multiscore <pack>.key.json <answers>.jsonl`",
        "none": "ไม่มี",
    },
}


def parse_specs(items):
    out = []
    for s in items:
        path, _, name = s.partition("::")
        out.append((path, name or os.path.splitext(os.path.basename(path))[0].split(".")[0]))
    return out


def plan_fixes(pairs, fix_min):
    """Collect, for every operation in a within-API pair at or above fix_min, the operations it
    collides with, strongest first."""
    partners = defaultdict(list)  # (api, op) -> [(sim, other_side, self_side)]
    for p in pairs:
        if p["kind"] != "within-api" or RANK[p["severity"]] < RANK[fix_min]:
            continue
        for me, other in (("a", "b"), ("b", "a")):
            partners[(p[me]["api"], p[me]["op"])].append((p["similarity"], p[other], p[me]))
    return partners


def rewrite(op_card, others):
    """New summary leads with what this operation is (from its operationId); the description
    keeps the original text and adds what differs from the operations it collides with."""
    h = col.humanize(op_card["id"])
    lead = h[:1].upper() + h[1:]
    orig_sum = op_card["summary"] or op_card["description"].split(". ")[0][:90]
    summary = f"{lead}: {orig_sum}" if orig_sum else lead
    notes = []
    for _, other_side, _ in sorted(others, key=lambda x: -x[0])[:3]:
        o = {"id": other_side["op"], "method": other_side["method"], "path": other_side["path"],
             "params": [], "body": []}
        only_a, _ = col.path_diff(op_card, o)
        bit = f"not '{col.humanize(other_side['op'])}'"
        if only_a:
            bit += f" (this one: path {'/'.join(only_a)})"
        notes.append(bit)
    desc = op_card["description"] or ""
    extra = f"Operation: {h}. " + ("This is " + "; ".join(notes) + "." if notes else "")
    description = (extra + "\n\n" + desc).strip()
    return {"summary": summary, "description": description}


def apply_fixes(spec, api, fixes, cards_by_id):
    spec = copy.deepcopy(spec)
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for m in HTTP_METHODS:
            op = item.get(m)
            if not isinstance(op, dict):
                continue
            opid = op.get("operationId") or f"{m.upper()} {path}"
            f = fixes.get(api, {}).get(opid)
            if f:
                op["summary"], op["description"] = f["summary"], f["description"]
    return spec


def retrieval(spec_objs, tasks_by_api):
    """BM25 tool retrieval over all APIs merged: top-1 and top-5 hit rates."""
    cards = []
    for api, spec in spec_objs:
        for c in agenttest.build_cards(spec):
            cards.append((api, c))
    engine = agenttest.BM25([agenttest.tokens(agenttest.card_text(c)) for _, c in cards])
    n = top1 = top5 = 0
    for api, tasks in tasks_by_api.items():
        for t in tasks:
            order = engine.rank(agenttest.tokens(t["task"]))
            ranked = [(cards[i][0], cards[i][1]["id"]) for i in order[:5]]
            ok = [k for k, (a, o) in enumerate(ranked) if a == api and o in t["expect"]]
            n += 1
            top1 += bool(ok and ok[0] == 0)
            top5 += bool(ok)
    return (round(100 * top1 / n, 1), round(100 * top5 / n, 1), n) if n else None


def count_within(pairs):
    c = Counter(p["severity"] for p in pairs if p["kind"] == "within-api")
    return c, sum(c.values())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check -> fix -> before/after report for agent tool confusion.")
    ap.add_argument("specs", nargs="+", help="SPEC or SPEC::name")
    ap.add_argument("--tasks", action="append", default=[], help="name=TASKS.json (optional, repeatable)")
    ap.add_argument("--out", default="agentfix-out")
    ap.add_argument("--fix-min", choices=list(RANK), default="high")
    ap.add_argument("--lang", choices=["th", "en"], default="th")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    L = T[a.lang]
    os.makedirs(a.out, exist_ok=True)
    specs = parse_specs(a.specs)
    raw = [(name, load_spec(path)) for path, name in specs]

    # 1) check
    n_tools, pairs = col.analyse(specs)
    plan = plan_fixes(pairs, a.fix_min)
    fixes = defaultdict(dict)
    for api, spec in raw:
        cards = {c["id"]: c for c in agenttest.build_cards(spec)}
        for (papi, op), others in plan.items():
            if papi == api and op in cards:
                fixes[api][op] = rewrite(cards[op], others)

    # 2) fix
    fixed = []
    for (path, name), (_, spec) in zip(specs, raw):
        new = apply_fixes(spec, name, fixes, None)
        out = os.path.join(a.out, f"{name}.fixed.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False, indent=1, default=str)  # YAML dates -> text
        fixed.append((out, name, new))
    with open(os.path.join(a.out, "fixes.json"), "w", encoding="utf-8") as f:
        json.dump(fixes, f, ensure_ascii=False, indent=1)

    # 3) after
    _, pairs_after = col.analyse([(p, n) for p, n, _ in fixed])
    sb = {name: Scorer(spec).run()["score"] for name, spec in raw}
    sa = {name: Scorer(spec).run()["score"] for _, name, spec in fixed}
    cb, tb = count_within(pairs)
    ca, ta = count_within(pairs_after)
    cross = [p for p in pairs if p["kind"] == "cross-api"]

    tasks_by_api = {}
    for t in a.tasks:
        name, _, path = t.partition("=")
        tasks_by_api[name] = agenttest.load_tasks(path)
    rb = ra = None
    if tasks_by_api:
        rb = retrieval(raw, tasks_by_api)
        ra = retrieval([(n, s) for _, n, s in fixed], tasks_by_api)
        tmap = {n: p for n, p in (t.partition("=")[::2] for t in a.tasks)}
        for label, src in (("before", [(p, n) for p, n in specs]), ("after", [(p, n) for p, n, _ in fixed])):
            pairs_arg = [f"{p}::{tmap[n]}" for p, n in src if n in tmap]
            ns = SimpleNamespace(pairs=pairs_arg, out=os.path.join(a.out, f"pack.{label}.md"), seed=a.seed, fixes=None)
            with open(os.devnull, "w") as dn:
                old, sys.stdout = sys.stdout, dn
                try:
                    agenttest.cmd_multi(ns)
                finally:
                    sys.stdout = old

    # 4) report
    nfix = sum(len(v) for v in fixes.values())
    r = [f"# {L['title']}", "", f"agentfix {__version__} · {L['apis']}: {', '.join(n for _, n in specs)} · "
         f"{n_tools} {L['tools']} · fix-min {a.fix_min}", "",
         f"| | {L['before']} | {L['after']} |", "|---|---|---|"]
    for n in sb:
        r.append(f"| {L['static']} · {n} | {sb[n]} | {sa[n]} |")
    for sev in ("critical", "high", "medium"):
        r.append(f"| {L['coll']} · {sev} | {cb.get(sev, 0)} | {ca.get(sev, 0)} |")
    r.append(f"| {L['coll']} · total | {tb} | {ta} |")
    r.append(f"| {L['fixed']} | - | {nfix} |")
    if rb:
        r.append(f"| {L['ret']} · top-1 ({rb[2]} tasks) | {rb[0]}% | {ra[0]}% |")
        r.append(f"| {L['ret']} · top-5 | {rb[1]}% | {ra[1]}% |")
    r += ["", f"## {L['cross']} ({len(cross)})", "", L["cross_note"], ""]
    for p in cross[:30] or []:
        r.append(f"- **{p['severity']}** `{p['a']['api']}:{p['a']['op']}` ⇄ `{p['b']['api']}:{p['b']['op']}` "
                 f"— \"{p['a']['text'][:60]}\" / \"{p['b']['text'][:60]}\"")
    if not cross:
        r.append(f"- {L['none']}")
    r += ["", f"## {L['examples']}", ""]
    shown = 0
    for api, ops in fixes.items():
        for op, fx in list(ops.items())[:3]:
            r.append(f"- `{api}:{op}` → **{fx['summary'][:120]}**")
            shown += 1
    if tasks_by_api:
        r += ["", f"## {L['packs']}", "", L["packs_note"], "", "- `pack.before.md`", "- `pack.after.md`"]
    rep = "\n".join(r) + "\n"
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write(rep)
    print(rep)
    print(f"Wrote {a.out}/report.md, fixes.json and {len(fixed)} fixed spec(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
