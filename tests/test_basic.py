import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from toolclash import collisions as col  # noqa: E402
from toolclash.agentready import Scorer, load_spec  # noqa: E402

BAD = os.path.join(ROOT, "examples", "bad.json")
GOOD = os.path.join(ROOT, "examples", "good.json")


def run(*args):
    return subprocess.run([sys.executable, "-m", "toolclash", *args], cwd=ROOT,
                          capture_output=True, text=True)


class TestToolclash(unittest.TestCase):
    def test_good_scores_higher_than_bad(self):
        good = Scorer(load_spec(GOOD)).run()
        bad = Scorer(load_spec(BAD)).run()
        self.assertGreater(good["score"], bad["score"])

    def test_cli_help_and_version(self):
        self.assertEqual(run("--help").returncode, 0)
        out = run("--version")
        self.assertEqual(out.returncode, 0)
        self.assertIn("toolclash", out.stdout)

    def test_collisions_cli(self):
        out = run("collisions", BAD + "::bad", GOOD + "::good")
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_fix_writes_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = run("fix", BAD + "::bad", GOOD + "::good", "--out", d, "--lang", "en")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertTrue(os.path.exists(os.path.join(d, "report.md")))
            with open(os.path.join(d, "fixes.json")) as f:
                json.load(f)

    def test_mcp_tools_input(self):
        tools = {"tools": [
            {"name": "add_sub_issue", "description": "Add a sub-issue to a parent issue.",
             "inputSchema": {"type": "object", "properties": {"sub_issue_id": {"type": "integer"}}}},
            {"name": "sub_issue_write", "description": "Add a sub-issue to a parent issue.",
             "inputSchema": {"type": "object", "properties": {"method": {"type": "string"}}}},
            {"name": "get_me", "annotations": {"title": "Get my user profile"}, "description": "Get the authenticated user.",
             "inputSchema": {"type": "object"}},
        ]}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tools.json")
            with open(path, "w") as f:
                json.dump(tools, f)
            n, pairs = col.analyse([(path, "mcp")])
            self.assertEqual(n, 3)
            self.assertEqual(pairs[0]["severity"], "critical")
            self.assertEqual({pairs[0]["a"]["op"], pairs[0]["b"]["op"]}, {"add_sub_issue", "sub_issue_write"})
            # a directory of one-tool files (e.g. tool snapshots) works too
            os.mkdir(os.path.join(d, "snaps"))
            for t in tools["tools"]:
                with open(os.path.join(d, "snaps", t["name"] + ".snap"), "w") as f:
                    json.dump(t, f)
            self.assertEqual(col.analyse([(os.path.join(d, "snaps"), "mcp")])[0], 3)

    def test_different_actions_are_not_a_clash(self):
        spec = {"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": {
            "/cfg": {"get": {"operationId": "getCfg", "summary": "Gets project's storage config"},
                     "patch": {"operationId": "updateCfg", "summary": "Updates project's storage config"}}}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            with open(path, "w") as f:
                json.dump(spec, f)
            self.assertEqual(col.analyse([(path, "s")])[1], [])


if __name__ == "__main__":
    unittest.main()
