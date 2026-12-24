#!/usr/bin/env python3
"""agentready - score how ready an OpenAPI spec is for AI agents.

Prototype v0.1 (local only, not published).
Needs only Python 3.9+. PyYAML is optional (only for .yaml specs).

Usage:
    python agentready.py SPEC [--lang th|en] [--json OUT.json] [--md OUT.md] [--top N]
"""
from __future__ import annotations

import argparse
import json
import os
import math
import re
import sys
from collections import Counter, defaultdict

__version__ = "0.1.0"

HTTP_METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")

# ---------------------------------------------------------------------------
# Text for each check: (English, Thai). "fix" is the suggested fix.
# ---------------------------------------------------------------------------
CHECKS = {
    "op_id": {
        "cat": "naming",
        "en": ("Operation has no operationId", "Add a unique operationId such as `listInvoices` or `createCustomer`. Agents use it as the tool name."),
        "th": ("operation ไม่มี operationId", "เพิ่ม operationId ที่ไม่ซ้ำ เช่น `listInvoices` หรือ `createCustomer` เพราะ agent ใช้เป็นชื่อเครื่องมือ"),
    },
    "op_id_dup": {
        "cat": "naming",
        "en": ("operationId is used more than once", "Make every operationId unique, or tool names will collide."),
        "th": ("operationId ซ้ำกัน", "ทำให้ operationId ไม่ซ้ำกัน ไม่เช่นนั้นชื่อเครื่องมือจะชนกัน"),
    },
    "op_id_vague": {
        "cat": "naming",
        "en": ("operationId is vague (generic or numbered)", "Use verb + noun, e.g. `getUserById` instead of `get1` or `handler`."),
        "th": ("operationId กำกวม (ทั่วไปเกินหรือมีเลขต่อท้าย)", "ใช้รูป กริยา+คำนาม เช่น `getUserById` แทน `get1` หรือ `handler`"),
    },
    "summary": {
        "cat": "descriptions",
        "en": ("Operation has no summary", "Add a one-line summary of what the call does."),
        "th": ("operation ไม่มี summary", "เพิ่ม summary หนึ่งบรรทัดว่าคำสั่งนี้ทำอะไร"),
    },
    "description": {
        "cat": "descriptions",
        "en": ("Operation description is missing or too short (<40 chars)", "Explain when to use this call, what it returns and its side effects."),
        "th": ("คำอธิบาย operation ไม่มีหรือสั้นเกินไป (<40 ตัวอักษร)", "อธิบายว่าควรเรียกเมื่อไร ได้อะไรกลับมา และมีผลข้างเคียงอะไร"),
    },
    "param_desc": {
        "cat": "parameters",
        "en": ("Parameter has no description", "Describe each parameter: meaning, format and an example value."),
        "th": ("parameter ไม่มีคำอธิบาย", "อธิบายแต่ละ parameter: ความหมาย รูปแบบ และตัวอย่างค่า"),
    },
    "param_type": {
        "cat": "parameters",
        "en": ("Parameter has no schema type", "Give the parameter a schema with a type (string, integer...)."),
        "th": ("parameter ไม่ระบุชนิดข้อมูล", "ใส่ schema และ type ให้ parameter (string, integer ...)"),
    },
    "body_prop_desc": {
        "cat": "parameters",
        "en": ("Request body field has no description", "Describe every request body field so the agent knows what to send."),
        "th": ("ฟิลด์ใน request body ไม่มีคำอธิบาย", "อธิบายทุกฟิลด์ใน request body เพื่อให้ agent รู้ว่าต้องส่งอะไร"),
    },
    "success_schema": {
        "cat": "responses",
        "en": ("Success response has no schema", "Add a schema for the 2xx response so the agent can read the result."),
        "th": ("response สำเร็จ (2xx) ไม่มี schema", "ใส่ schema ให้ response 2xx เพื่อให้ agent อ่านผลลัพธ์ได้"),
    },
    "error_resp": {
        "cat": "errors",
        "en": ("No error response (4xx/5xx/default) is documented", "Document error responses so the agent can recover instead of retrying blindly."),
        "th": ("ไม่ได้ระบุ response กรณีผิดพลาด (4xx/5xx/default)", "ระบุ response กรณีผิดพลาด เพื่อให้ agent แก้ตัวได้แทนการลองซ้ำมั่ว ๆ"),
    },
    "error_schema": {
        "cat": "errors",
        "en": ("Error response has no schema", "Give errors a schema with a message/code field the agent can read."),
        "th": ("response ผิดพลาดไม่มี schema", "ใส่ schema ของ error ที่มีฟิลด์ message/code ให้ agent อ่านได้"),
    },
    "examples": {
        "cat": "examples",
        "en": ("No example for request or response", "Add `example`/`examples` to parameters, body or response. Agents copy patterns from examples."),
        "th": ("ไม่มีตัวอย่าง (example) ทั้ง request และ response", "เพิ่ม `example`/`examples` เพราะ agent เลียนแบบรูปแบบจากตัวอย่างได้ดี"),
    },
    "auth_defined": {
        "cat": "auth",
        "en": ("No security scheme is defined", "Define components.securitySchemes and say how to get a key."),
        "th": ("ไม่ได้กำหนดวิธียืนยันตัวตน (security scheme)", "กำหนด components.securitySchemes และบอกวิธีขอ key"),
    },
    "auth_desc": {
        "cat": "auth",
        "en": ("Security scheme has no description", "Explain in the scheme description where the key goes and how to get one."),
        "th": ("security scheme ไม่มีคำอธิบาย", "อธิบายว่าใส่ key ตรงไหนและขอ key ได้อย่างไร"),
    },
    "ambiguous": {
        "cat": "ambiguity",
        "en": ("Two operations are described almost the same way", "Say how they differ (scope, input, side effect) so the agent picks the right one."),
        "th": ("มี 2 operation ที่คำอธิบายแทบเหมือนกัน", "เขียนให้เห็นความต่าง (ขอบเขต ข้อมูลเข้า ผลข้างเคียง) เพื่อให้ agent เลือกถูกตัว"),
    },
}

# Weight of each category in the final score (sum = 100).
CATEGORY_WEIGHTS = {
    "naming": 10,
    "descriptions": 20,
    "parameters": 20,
    "responses": 10,
    "errors": 15,
    "examples": 10,
    "auth": 5,
    "ambiguity": 10,
}
# Categories that only make sense for HTTP APIs, skipped when the input is MCP tools.
MCP_SKIP = {"responses", "errors", "examples", "auth"}
CATEGORY_NAMES = {
    "naming": ("Naming", "การตั้งชื่อ"),
    "descriptions": ("Descriptions", "คำอธิบาย"),
    "parameters": ("Parameters", "พารามิเตอร์"),
    "responses": ("Responses", "ผลลัพธ์"),
    "errors": ("Errors", "การแจ้งข้อผิดพลาด"),
    "examples": ("Examples", "ตัวอย่าง"),
    "auth": ("Auth", "การยืนยันตัวตน"),
    "ambiguity": ("Ambiguity", "ความกำกวม"),
}

VAGUE_ID = re.compile(r"^(get|post|put|patch|delete|handler|endpoint|operation|op|api|func|method|default)?_?\d*$", re.I)
NUMBERED_ID = re.compile(r"(_|\D)\d+$")
TAG_RE = re.compile(r"<[^>]+>")
WORD_RE = re.compile(r"[a-z]{3,}")
STOP = set("the and for with this that from are you your will can its use used using which when returns return object objects all any into given".split())


# ---------------------------------------------------------------------------
# Loading and $ref resolution
# ---------------------------------------------------------------------------
def _read_any(path: str):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if path.lower().endswith((".yaml", ".yml")) or not text.lstrip()[:1] in ("{", "["):
        try:
            import yaml  # type: ignore
        except ImportError:
            sys.exit("This spec is YAML. Install PyYAML first: pip install pyyaml")
        return yaml.safe_load(text)
    return json.loads(text)


def _mcp_tools(doc):
    """Return the list of MCP tools in doc, or None if doc is not an MCP tool list.
    Accepts a tools/list result ({"tools": [...]}), a JSON-RPC response ({"result": {"tools": [...]}}),
    a bare list of tools, or one tool ({"name", "inputSchema"})."""
    if isinstance(doc, dict) and isinstance(doc.get("result"), dict):
        doc = doc["result"]
    if isinstance(doc, dict) and isinstance(doc.get("tools"), list) and "paths" not in doc:
        doc = doc["tools"]
    if isinstance(doc, dict) and "name" in doc and ("inputSchema" in doc or "input_schema" in doc):
        doc = [doc]
    if isinstance(doc, list) and doc and all(isinstance(t, dict) and "name" in t for t in doc):
        return doc
    return None


def mcp_to_openapi(tools, title="MCP server") -> dict:
    """Turn MCP tools into a minimal OpenAPI document (one POST /tools/<name> per tool), so every
    check that reads OpenAPI also reads MCP: tool name -> operationId, title -> summary,
    description -> description, inputSchema -> JSON request body."""
    paths = {}
    for t in tools:
        name = str(t["name"])
        ann = t.get("annotations") or {}
        title_ = t.get("title") or ann.get("title") or ""
        op = {"operationId": name, "summary": title_, "description": t.get("description") or ""}
        schema = t.get("inputSchema") or t.get("input_schema")
        if isinstance(schema, dict):
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema}}}
        op["responses"] = {"200": {"description": "Tool result"}}
        paths["/tools/" + name] = {"post": op}
    return {"openapi": "3.0.0", "info": {"title": title, "version": "mcp"}, "paths": paths,
            "x-toolclash-source": "mcp"}


def load_spec(path: str) -> dict:
    """Load an OpenAPI spec (JSON/YAML) or MCP tools: a tools/list JSON file, or a directory of
    one-tool JSON files (e.g. a server's tool snapshots)."""
    if os.path.isdir(path):
        tools = []
        for fn in sorted(os.listdir(path)):
            if fn.lower().endswith((".json", ".snap")):
                found = _mcp_tools(_read_any(os.path.join(path, fn)))
                if found:
                    tools.extend(found)
        if not tools:
            sys.exit(f"No MCP tool JSON files found in {path}")
        return mcp_to_openapi(tools, os.path.basename(os.path.normpath(path)))
    doc = _read_any(path)
    tools = _mcp_tools(doc)
    if tools is not None:
        return mcp_to_openapi(tools, os.path.basename(path))
    return doc


class Resolver:
    def __init__(self, spec: dict):
        self.spec = spec

    def get(self, node):
        """Follow local $ref chains (#/...). Remote refs are left as they are."""
        seen = set()
        while isinstance(node, dict) and "$ref" in node and isinstance(node["$ref"], str):
            ref = node["$ref"]
            if not ref.startswith("#/") or ref in seen:
                return node
            seen.add(ref)
            cur = self.spec
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(cur, dict) or part not in cur:
                    return node
                cur = cur[part]
            node = cur
        return node


def clean(text) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", TAG_RE.sub(" ", text)).strip()


def has_example(node, r: Resolver, depth=0) -> bool:
    node = r.get(node)
    if depth > 3 or not isinstance(node, dict):
        return False
    if "example" in node or "examples" in node:
        return True
    for key in ("schema", "items"):
        if key in node and has_example(node[key], r, depth + 1):
            return True
    for media in (node.get("content") or {}).values():
        if has_example(media, r, depth + 1):
            return True
    return False


def body_properties(schema, r: Resolver, depth=0):
    """Yield (name, prop_schema) for top-level body fields, following allOf."""
    schema = r.get(schema)
    if not isinstance(schema, dict) or depth > 3:
        return
    for sub in schema.get("allOf", []) or []:
        yield from body_properties(sub, r, depth + 1)
    for name, prop in (schema.get("properties") or {}).items():
        yield name, r.get(prop)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
class Scorer:
    def __init__(self, spec: dict):
        self.spec = spec
        self.r = Resolver(spec)
        # passes/totals per category, and failures per check
        self.passed = Counter()
        self.total = Counter()
        self.fails = defaultdict(list)   # check -> [location strings]
        self.ops = []                    # (location, opid, text for ambiguity)

    def check(self, key, ok: bool, where: str, weight: float = 1.0):
        cat = CHECKS[key]["cat"]
        self.total[cat] += weight
        if ok:
            self.passed[cat] += weight
        else:
            self.fails[key].append(where)

    def run(self):
        version = str(self.spec.get("openapi") or self.spec.get("swagger") or "")
        paths = self.spec.get("paths") or {}
        id_count = Counter()
        for path, item in paths.items():
            item = self.r.get(item)
            if not isinstance(item, dict):
                continue
            shared_params = item.get("parameters", []) or []
            for method in HTTP_METHODS:
                op = item.get(method)
                if not isinstance(op, dict):
                    continue
                self.check_operation(path, method, op, shared_params, version, id_count)
        for opid, n in id_count.items():
            if n > 1:
                self.fails["op_id_dup"].append(f"{opid} (x{n})")
                self.total["naming"] += n
        self.check_auth(version)
        self.check_ambiguity()
        return self.report()

    def check_operation(self, path, method, op, shared_params, version, id_count):
        where = f"{method.upper()} {path}"
        opid = op.get("operationId")
        self.check("op_id", bool(opid), where)
        if opid:
            id_count[opid] += 1
            self.total["naming"] += 1
            self.passed["naming"] += 1  # counted as pass; duplicates subtract later
            vague = bool(VAGUE_ID.match(opid)) or bool(NUMBERED_ID.search(opid))
            self.check("op_id_vague", not vague, f"{where} ({opid})")

        summary = clean(op.get("summary"))
        desc = clean(op.get("description"))
        self.check("summary", bool(summary), where)
        self.check("description", len(desc) >= 40, where)

        # Parameters (path-level + operation-level)
        params = [self.r.get(p) for p in list(shared_params) + list(op.get("parameters", []) or [])]
        any_example = False
        for p in params:
            if not isinstance(p, dict):
                continue
            pname = f"{where} · {p.get('in', '?')}:{p.get('name', '?')}"
            pdesc = clean(p.get("description"))
            self.check("param_desc", len(pdesc) >= 10, pname)
            sch = self.r.get(p.get("schema")) if "schema" in p else p  # Swagger 2 puts type on param
            self.check("param_type", isinstance(sch, dict) and bool(sch.get("type") or sch.get("$ref") or sch.get("oneOf") or sch.get("anyOf") or sch.get("enum")), pname)
            any_example |= has_example(p, self.r)

        # Request body (OpenAPI 3) or body parameter (Swagger 2)
        body = self.r.get(op.get("requestBody"))
        schemas = []
        if isinstance(body, dict):
            for media in (body.get("content") or {}).values():
                if isinstance(media, dict) and "schema" in media:
                    schemas.append(media["schema"])
                    break
            any_example |= has_example(body, self.r)
        for p in params:
            if isinstance(p, dict) and p.get("in") == "body" and "schema" in p:
                schemas.append(p["schema"])
        for sch in schemas:
            for name, prop in body_properties(sch, self.r):
                pdesc = clean(prop.get("description")) if isinstance(prop, dict) else ""
                self.check("body_prop_desc", len(pdesc) >= 10, f"{where} · body:{name}", weight=0.5)

        # Responses
        responses = op.get("responses") or {}
        success = [(c, self.r.get(v)) for c, v in responses.items() if str(c).startswith("2")]
        errors = [(c, self.r.get(v)) for c, v in responses.items() if str(c)[:1] in ("4", "5") or str(c) == "default"]

        def resp_has_schema(resp):
            if not isinstance(resp, dict):
                return False
            if "schema" in resp:  # Swagger 2
                return True
            return any(isinstance(m, dict) and "schema" in m for m in (resp.get("content") or {}).values())

        if success:
            no_body_ok = method in ("delete", "head") or any(c in ("204", "202") for c, _ in success)
            self.check("success_schema", no_body_ok or any(resp_has_schema(v) for _, v in success), where)
            any_example |= any(has_example(v, self.r) for _, v in success)
        else:
            self.check("success_schema", False, where)
        self.check("error_resp", bool(errors), where, weight=2)
        if errors:
            self.check("error_schema", any(resp_has_schema(v) for _, v in errors), where)
        self.check("examples", any_example, where)

        # Compare only what an agent reads (summary + description), not the id: two tools with
        # different ids but the same description give the agent nothing to choose by.
        text = " ".join([summary, desc]) or (opid or "")
        self.ops.append((where, opid or where, text))

    def check_auth(self, version):
        schemes = (self.spec.get("components") or {}).get("securitySchemes") or self.spec.get("securityDefinitions") or {}
        self.check("auth_defined", bool(schemes), "spec", weight=3)
        for name, s in schemes.items():
            s = self.r.get(s)
            self.check("auth_desc", isinstance(s, dict) and len(clean(s.get("description"))) >= 15, f"securityScheme:{name}")

    def check_ambiguity(self, threshold=0.88):
        """Flag operation pairs whose text is nearly the same (TF-IDF cosine).
        Uses an inverted index so it stays fast on specs with 1000+ operations."""
        docs = []
        df = Counter()
        for _, _, text in self.ops:
            toks = [w for w in WORD_RE.findall(text.lower()) if w not in STOP]
            tf = Counter(toks)
            docs.append(tf)
            df.update(tf.keys())
        n = len(docs) or 1
        vecs = []
        for tf in docs:
            v = {w: c * math.log((n + 1) / (df[w] + 1)) for w, c in tf.items()}
            norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
            vecs.append({w: x / norm for w, x in v.items() if x > 0})
        index = defaultdict(list)
        for i, v in enumerate(vecs):
            for w in v:
                index[w].append(i)
        flagged = set()
        for i, v in enumerate(vecs):
            scores = defaultdict(float)
            for w, x in v.items():
                postings = index[w]
                if len(postings) > 200:  # very common word: skip, cheap and low signal
                    continue
                for j in postings:
                    if j > i:
                        scores[j] += x * vecs[j][w]
            for j, s in scores.items():
                if s >= threshold:
                    flagged.add(i)
                    flagged.add(j)
                    self.fails["ambiguous"].append(f"{self.ops[i][1]} ≈ {self.ops[j][1]} ({s:.2f})")
        self.total["ambiguity"] += len(self.ops)
        self.passed["ambiguity"] += len(self.ops) - len(flagged)

    def report(self):
        # duplicates: remove the passes we granted earlier
        dup_n = sum(int(x.rsplit("(x", 1)[1].rstrip(")")) for x in self.fails.get("op_id_dup", []))
        self.passed["naming"] -= dup_n
        cats = {}
        score = 0.0
        weight_used = 0.0
        # MCP tools have no HTTP responses, error codes or auth schemes: score only what applies
        skip = MCP_SKIP if self.spec.get("x-toolclash-source") == "mcp" else set()
        if skip:
            for k in [k for k in self.fails if CHECKS.get(k, {}).get("cat") in skip]:
                del self.fails[k]
        for cat, w in CATEGORY_WEIGHTS.items():
            t = self.total[cat]
            if t <= 0 or cat in skip:
                continue
            pct = max(0.0, self.passed[cat]) / t
            cats[cat] = round(pct * 100, 1)
            score += pct * w
            weight_used += w
        final = round(score / weight_used * 100) if weight_used else 0
        info = self.spec.get("info") or {}
        return {
            "tool": "agentready",
            "version": __version__,
            "api": info.get("title", "?"),
            "api_version": info.get("version", "?"),
            "spec_format": str(self.spec.get("openapi") or ("swagger " + str(self.spec.get("swagger", "?")))),
            "operations": len(self.ops),
            "score": final,
            "grade": grade(final),
            "categories": cats,
            "issues": {k: {"count": len(v), "examples": v[:5]} for k, v in sorted(self.fails.items(), key=lambda kv: -len(kv[1]))},
        }


def grade(score: int) -> str:
    for cut, g in ((90, "A"), (80, "B"), (70, "C"), (60, "D")):
        if score >= cut:
            return g
    return "F"


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def bar(pct: float, width=20) -> str:
    filled = int(round(pct / 100 * width))
    return "#" * filled + "." * (width - filled)


def render_text(res: dict, lang: str, top: int) -> str:
    li = 0 if lang == "en" else 1
    L = []
    head = "Agent-readiness score" if lang == "en" else "คะแนนความพร้อมสำหรับ AI agent"
    L.append(f"{head}: {res['api']} ({res['api_version']}, {res['spec_format']})")
    L.append(f"  {res['score']}/100  grade {res['grade']}   operations: {res['operations']}")
    L.append("")
    for cat, pct in res["categories"].items():
        L.append(f"  {CATEGORY_NAMES[cat][li]:<20} {bar(pct)} {pct:5.1f}%  (w{CATEGORY_WEIGHTS[cat]})")
    L.append("")
    L.append("Top fixes:" if lang == "en" else "สิ่งที่ควรแก้ก่อน:")
    for i, (key, item) in enumerate(list(res["issues"].items())[:top], 1):
        title, fix = CHECKS[key][lang]
        L.append(f"  {i}. [{item['count']}] {title}")
        L.append(f"     -> {fix}")
        for ex in item["examples"][:3]:
            L.append(f"        e.g. {ex}")
    return "\n".join(L)


def render_md(res: dict, lang: str) -> str:
    li = 0 if lang == "en" else 1
    L = [f"# {res['api']} — {res['score']}/100 (grade {res['grade']})", "",
         f"Spec: {res['spec_format']} · version {res['api_version']} · {res['operations']} operations", "",
         "| Category | Score | Weight |", "|---|---|---|"]
    for cat, pct in res["categories"].items():
        L.append(f"| {CATEGORY_NAMES[cat][li]} | {pct}% | {CATEGORY_WEIGHTS[cat]} |")
    L += ["", "## " + ("Issues" if lang == "en" else "ปัญหาที่พบ"), ""]
    for key, item in res["issues"].items():
        title, fix = CHECKS[key][lang]
        L.append(f"- **{title}** ({item['count']}): {fix}")
        for ex in item["examples"][:3]:
            L.append(f"  - `{ex}`")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score an OpenAPI spec for AI-agent readiness.")
    ap.add_argument("spec", help="path to an OpenAPI 3.x / Swagger 2.0 file (.json or .yaml)")
    ap.add_argument("--lang", choices=["en", "th"], default="en")
    ap.add_argument("--json", dest="json_out", help="write the full result as JSON")
    ap.add_argument("--md", dest="md_out", help="write a Markdown report")
    ap.add_argument("--top", type=int, default=6, help="how many fixes to show (default 6)")
    ap.add_argument("--min-score", type=int, help="exit with code 1 if the score is below this (for CI)")
    args = ap.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles
        except Exception:
            pass

    res = Scorer(load_spec(args.spec)).run()
    print(render_text(res, args.lang, args.top))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
    if args.md_out:
        with open(args.md_out, "w", encoding="utf-8") as f:
            f.write(render_md(res, args.lang))
    if args.min_score is not None and res["score"] < args.min_score:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
