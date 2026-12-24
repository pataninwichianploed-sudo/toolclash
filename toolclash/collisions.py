#!/usr/bin/env python3
"""collisions.py - find tools (API operations) that an AI agent is likely to mix up.

Why: in our hidden-name test (RESULTS.md, round 4) every model error came from tools whose
descriptions were identical or nearly identical, inside one API or across APIs an agent is
connected to at the same time. This checker finds those pairs from the specs alone and
proposes a disambiguated description for each tool in a pair.

Usage:
  python collisions.py SPEC[::name] [SPEC[::name] ...] [--top N] [--json] [--fixes OUT.json]

  --within T   similarity to flag a pair inside one API (default 0.80)
  --cross T    similarity to flag a pair across two APIs (default 0.65)
  --fixes F    write {api: {operationId: new description}} for flagged tools
  --fix-min S  lowest severity that gets a fix: critical, high (default) or medium

Only the text an agent reads is compared (summary + description), not the operationId:
many tool-search pipelines rank on the description, and a description that repeats another
tool's word for word gives the agent nothing to choose by.
Standard library only (PyYAML optional, for YAML specs).
"""
import argparse
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from .agentready import load_spec
except ImportError:
    from agentready import load_spec
try:
    from .agenttest import build_cards
except ImportError:
    from agenttest import build_cards

WORD = re.compile(r"[a-z][a-z0-9]+")
STOP = set("""a an the of for to in on and or by with from this that is are be as at it its
given your you will can may returns return get gets specified specific""".split())


def label(c) -> str:
    """The text an agent sees for a tool (same rule as agenttest multi)."""
    s, d = c["summary"], c["description"]
    out = s or d[:100]
    if s and d and len(out) < 60:
        out += " - " + d[:80]
    return out


def norm(text: str) -> str:
    return " ".join(WORD.findall(text.lower()))


def tfidf(texts):
    docs = [Counter(w for w in WORD.findall(t.lower()) if w not in STOP) for t in texts]
    df = Counter()
    for d in docs:
        df.update(d.keys())
    n = len(docs) or 1
    vecs = []
    for tf in docs:
        v = {w: c * math.log((n + 1) / (df[w] + 1)) for w, c in tf.items()}
        nm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / nm for w, x in v.items() if x > 0})
    return vecs


SYN = {"retrieve": "get", "fetch": "get", "read": "get", "show": "get", "obtain": "get", "lookup": "get",
       "remove": "delete", "destroy": "delete", "erase": "delete", "drop": "delete",
       "add": "create", "new": "create", "insert": "create", "make": "create",
       "edit": "update", "modify": "update", "change": "update", "patch": "update", "replace": "update",
       "me": "authenticated", "current": "authenticated", "myself": "authenticated", "logged": "authenticated",
       "account": "user", "profile": "user", "org": "organization", "repo": "repository"}
SIG_STOP = STOP | {"details", "detail", "info", "information", "all", "list", "endpoint", "item", "items", "data"}


def signature(c) -> frozenset:
    """Action + object words of the tool's title, with synonyms and plurals folded, so that
    'Remove an organization member' and 'Delete Member from Organization' match."""
    title = c["summary"] or re.split(r"(?<=[.!?])\s", c["description"] + " ")[0]
    out = set()
    for w in WORD.findall(title.lower()):
        w = SYN.get(w, w)
        if w in SIG_STOP:
            continue
        out.add(SYN.get(w[:-1], w[:-1]) if w.endswith("s") and len(w) > 3 else w)
    return frozenset(out)


ACTION = {}
for _cls, _words in {
        "read": "get gets list lists retrieve retrieves fetch fetches read reads show shows find finds search "
                "searches query queries lookup download downloads export exports check checks count counts",
        "create": "create creates add adds new insert inserts make makes register registers upload uploads post",
        "update": "update updates edit edits modify modifies change changes patch patches replace replaces set "
                  "sets rename renames",
        "delete": "delete deletes remove removes destroy destroys erase erases drop drops revoke revokes "
                  "unregister purge purges"}.items():
    for _w in _words.split():
        ACTION[_w] = _cls


def action(c):
    """The kind of action the tool's title starts with (read/create/update/delete), or None.
    Two tools whose titles start with different kinds ("Get X" vs "Update X") are told apart by
    their first word, so a high text similarity between them is not a clash."""
    title = c["summary"] or c["description"]
    w = WORD.findall(title.lower()[:60])
    return ACTION.get(w[0]) if w else None


def pairs_above(vecs, threshold, allow):
    index = defaultdict(list)
    for i, v in enumerate(vecs):
        for w in v:
            index[w].append(i)
    for i, v in enumerate(vecs):
        sc = defaultdict(float)
        for w, x in v.items():
            for j in index[w]:
                if j > i and allow(i, j):
                    sc[j] += x * vecs[j][w]
        for j, s in sc.items():
            if s >= threshold:
                yield i, j, s


def path_diff(a, b):
    sa = [p for p in a["path"].strip("/").split("/")]
    sb = [p for p in b["path"].strip("/").split("/")]
    only_a = [p for p in sa if p not in sb and not p.startswith("{")]
    only_b = [p for p in sb if p not in sa and not p.startswith("{")]
    return only_a, only_b


def humanize(opid: str) -> str:
    s = re.sub(r"[._/\-]+", " ", opid)
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    return s.strip().lower()


def required_inputs(c):
    names = [p["name"] for p in c["params"] if p["required"] and p["in"] != "header"]
    names += [b["name"] for b in c["body"] if b["required"]]
    return names


def suggest(c, other, api, cross):
    """A deterministic rewrite that puts what tells this tool apart FIRST (product when two APIs
    collide, then the action from its id), keeps the original text, and ends with the facts that
    differ from the tool it collides with (method, path, required inputs).
    Round 5 showed a differentiator appended at the end is often missed."""
    base = label(c).rstrip(". ")
    h = humanize(c["id"])
    lead = (f"[{api}] " if cross else "") + h[:1].upper() + h[1:]
    only_a, _ = path_diff(c, other)
    extra = []
    if c["method"] != other["method"]:
        extra.append(f"HTTP {c['method']}")
    if only_a:
        extra.append("path " + "/".join(only_a))
    ia, ib = set(required_inputs(c)), set(required_inputs(other))
    if ia - ib:
        extra.append("needs " + ", ".join(sorted(ia - ib)[:4]))
    out = f"{lead}: {base}."
    if extra:
        out += " (" + "; ".join(extra) + ")"
    if not cross:
        out += f" Not '{humanize(other['id'])}'."
    return out


def analyse(specs, within=0.80, cross=0.65):
    tools = []  # (api, card)
    for path, name in specs:
        for c in build_cards(load_spec(path)):
            tools.append((name, c))
    texts = [label(c) for _, c in tools]
    vecs = tfidf(texts)
    found = []
    seen = set()
    # 1) exact duplicates of what the agent reads
    by_text = defaultdict(list)
    for i, t in enumerate(texts):
        if norm(t):
            by_text[norm(t)].append(i)
    for idx in by_text.values():
        for a in range(len(idx)):
            for b in range(a + 1, len(idx)):
                i, j = idx[a], idx[b]
                seen.add((i, j))
                found.append((i, j, 1.0, "identical"))
    # 1b) same title (summary) inside one API, even when the longer descriptions differ:
    # many agents show the title first, so two tools named the same are easy to mix up
    by_title = defaultdict(list)
    for i, (api, c) in enumerate(tools):
        if c["summary"]:
            by_title[(api, norm(c["summary"]))].append(i)
    for idx in by_title.values():
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                i, j = idx[x], idx[y]
                if (i, j) not in seen:
                    seen.add((i, j))
                    found.append((i, j, 0.95, "same-title"))
    # 2) near duplicates
    lo = min(within, cross)
    for i, j, s in pairs_above(vecs, lo, lambda i, j: True):
        if (i, j) in seen:
            continue
        same = tools[i][0] == tools[j][0]
        ai, aj = action(tools[i][1]), action(tools[j][1])
        if ai and aj and ai != aj:
            continue  # "Get X" vs "Update X": the first word already tells them apart
        if s >= (within if same else cross):
            found.append((i, j, s, "near"))
    # 3) across APIs: same action + object in the title, even with different words
    sigs = defaultdict(list)
    for i, (_, c) in enumerate(tools):
        sg = signature(c)
        if len(sg) >= 2:
            sigs[sg].append(i)
    keys = list(sigs)
    by_word = defaultdict(set)
    for k in keys:
        for w in k:
            by_word[w].add(k)
    done = {(i, j) for i, j, _, _ in found}
    for k in keys:
        cand = set()
        for w in k:
            cand |= by_word[w]
        for k2 in cand:
            jac = len(k & k2) / len(k | k2)
            if jac < 0.75:
                continue
            for i in sigs[k]:
                for j in sigs[k2]:
                    if i < j and tools[i][0] != tools[j][0] and (i, j) not in done:
                        done.add((i, j))
                        found.append((i, j, round(jac, 3), "same-action"))
    out = []
    for i, j, s, kind in sorted(found, key=lambda x: -x[2]):
        (api_a, a), (api_b, b) = tools[i], tools[j]
        is_cross = api_a != api_b
        sev = "critical" if kind == "identical" else ("high" if s >= 0.9 else "medium")
        if kind == "same-title":
            sev = "high"
        if kind == "same-action":
            sev = "critical" if s == 1 else "medium"
        out.append({
            "severity": sev, "kind": "cross-api" if is_cross else "within-api", "similarity": round(s, 3),
            "a": {"api": api_a, "op": a["id"], "method": a["method"], "path": a["path"], "text": texts[i],
                  "fix": suggest(a, b, api_a, is_cross)},
            "b": {"api": api_b, "op": b["id"], "method": b["method"], "path": b["path"], "text": texts[j],
                  "fix": suggest(b, a, api_b, is_cross)},
        })
    return len(tools), out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find tools an AI agent is likely to confuse.")
    ap.add_argument("specs", nargs="+", help="SPEC or SPEC::name (name defaults to the file name)")
    ap.add_argument("--within", type=float, default=0.80)
    ap.add_argument("--cross", type=float, default=0.65)
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fixes", help="write suggested descriptions to this JSON file")
    ap.add_argument("--fix-min", choices=["critical", "high", "medium"], default="high",
                    help="lowest severity to write a fix for (default high)")
    a = ap.parse_args(argv)
    specs = []
    for s in a.specs:
        path, _, name = s.partition("::")
        specs.append((path, name or os.path.splitext(os.path.basename(path))[0]))
    n, pairs = analyse(specs, a.within, a.cross)
    if a.fixes:
        fixes = defaultdict(dict)
        rank = {"critical": 3, "high": 2, "medium": 1}
        for p in pairs:
            if rank[p["severity"]] < rank[a.fix_min]:
                continue
            for side in ("a", "b"):
                t = p[side]
                fixes[t["api"]].setdefault(t["op"], t["fix"])  # first (strongest) collision wins
        with open(a.fixes, "w", encoding="utf-8") as f:
            json.dump(fixes, f, indent=1, ensure_ascii=False)
    if a.json:
        print(json.dumps({"tools": n, "pairs": pairs}, indent=1, ensure_ascii=False))
        return 0
    flagged = {(p[s]["api"], p[s]["op"]) for p in pairs for s in ("a", "b")}
    cnt = Counter((p["severity"], p["kind"]) for p in pairs)
    print(f"{n} tools from {len(specs)} API(s): {len(pairs)} confusable pairs, {len(flagged)} tools involved")
    for (sev, kind), c in sorted(cnt.items()):
        print(f"  {sev:8} {kind:10} {c}")
    print()
    for p in pairs[:a.top]:
        print(f"[{p['severity']}/{p['kind']} {p['similarity']:.2f}]")
        for s in ("a", "b"):
            t = p[s]
            print(f"   {t['api']}:{t['op']}  {t['method']} {t['path']}")
            print(f"      \"{t['text'][:110]}\"")
    if a.fixes:
        print(f"\nSuggested descriptions written to {a.fixes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
