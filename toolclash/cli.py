"""toolclash command line: `toolclash <command> ...`.

Commands:
  fix         check -> fix -> before/after report (default; same as agentfix.py)
  collisions  list operations an agent is likely to confuse, within and across APIs
  score       static agent-readiness score for one OpenAPI spec
  test        retrieval test, prompt packs and answer scoring (agenttest.py)
"""
import sys

USAGE = __doc__


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    if argv[0] in ("-V", "--version"):
        from toolclash import __version__
        print("toolclash", __version__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "fix":
        from toolclash import agentfix as m
    elif cmd == "collisions":
        from toolclash import collisions as m
    elif cmd == "score":
        from toolclash import agentready as m
    elif cmd == "test":
        from toolclash import agenttest as m
    else:
        from toolclash import agentfix as m
        rest = argv
    return m.main(rest) or 0


if __name__ == "__main__":
    raise SystemExit(main())
