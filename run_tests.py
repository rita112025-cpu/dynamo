# -*- coding: utf-8 -*-
"""Run every test suite in the repository and print one summary.

    python run_tests.py                 # all suites
    python run_tests.py toolkit pyrevit # only the named suites
    python run_tests.py --list          # show suite names and commands

Each suite runs in its own process from its own folder, because several suites
have a package named ``tests`` that would otherwise clash. A failing suite does
not stop the others. The exit code is 0 only if every selected suite passed.
Requires pytest (8.4 or newer, see toolkit/pytest.ini) for the pytest suites.
"""
import argparse
import os
import subprocess
import sys
import time
from typing import Dict, List, NamedTuple, Sequence

ROOT = os.path.dirname(os.path.abspath(__file__))


class Suite(NamedTuple):
    name: str
    folder: str
    args: Sequence[str]


PYTEST = ("-m", "pytest", "-q", "-p", "no:cacheprovider")
UNITTEST = ("-B", "-m", "unittest", "discover")

SUITES = (
    Suite("toolkit", "toolkit", PYTEST),
    Suite("pyrevit", "pyrevit", PYTEST + ("tests",)),
    Suite("batch_common", ".", PYTEST + ("batch_common/tests",)),
    Suite("command_center", "command_center", UNITTEST + ("-s", "tests", "-t", ".")),
    Suite("SCADA機櫃", "SCADA機櫃", UNITTEST + ("-s", "tests")),
)


def select(suites: Sequence[Suite], names: Sequence[str]) -> List[Suite]:
    """Return the suites whose name contains any of the given names (all when none are given)."""
    if not names:
        return list(suites)
    return [s for s in suites if any(n.lower() in s.name.lower() for n in names)]


def command(suite: Suite) -> List[str]:
    return [sys.executable] + list(suite.args)


def run_suite(suite: Suite) -> int:
    env = dict(os.environ)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"  # a broken global plugin must not abort the run
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.call(command(suite), cwd=os.path.join(ROOT, suite.folder), env=env)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("names", nargs="*", help="suite names (substring match); default all")
    parser.add_argument("--list", action="store_true", help="show the suites and exit")
    opts = parser.parse_args(argv)

    chosen = select(SUITES, opts.names)
    if not chosen:
        print("No suite matches %s. Available: %s" % (opts.names, ", ".join(s.name for s in SUITES)),
              file=sys.stderr)
        return 2
    if opts.list:
        for s in chosen:
            print("%-16s (cd %s) %s" % (s.name, s.folder, " ".join(command(s)[1:])))
        return 0

    results: Dict[str, Sequence[object]] = {}
    for s in chosen:
        print("\n=== %s ===" % s.name, flush=True)
        started = time.time()
        code = run_suite(s)
        results[s.name] = (code, time.time() - started)

    print("\n=== Summary ===")
    for name, (code, seconds) in results.items():
        print("%-6s %-16s %.1fs" % ("PASS" if code == 0 else "FAIL", name, seconds))
    return 0 if all(code == 0 for code, _ in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
