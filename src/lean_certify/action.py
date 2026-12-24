"""The step behind action.yml. Inputs come from the environment, never from shell text."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from . import SetupError, checkers, cli


def words(name: str) -> list[str]:
    return [w for w in re.split(r"[\s,]+", os.environ.get(name, "")) if w]


def emit(variable: str, text: str):
    path = os.environ.get(variable)
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def main() -> int:
    mode = os.environ.get("IN_MODE", "required")
    if mode not in ("required", "advisory"):
        print(f"lean-certify: mode is `required` or `advisory`, not {mode!r}", file=sys.stderr)
        return 2
    policy = words("IN_POLICY")
    if policy[:1] != ["standard"]:
        print("lean-certify: axiom-policy begins with `standard`", file=sys.stderr)
        return 2
    try:
        names = checkers.resolve(words("IN_CHECKERS"))
    except SetupError as e:
        print(f"lean-certify: {e}", file=sys.stderr)
        return 2
    if not names:
        print("lean-certify: name at least one checker", file=sys.stderr)
        return 2
    root = Path(os.environ.get("IN_DIRECTORY") or ".").absolute()
    # A checker that cannot be installed is reported by `check` as NOT_RUN.
    for n in names:
        cli.main(["doctor", "--project", str(root), "--install", n])
    if (root / "lean-toolchain").exists():
        cli.main(["doctor", "--project", str(root), "--install", "exporter"])
    bundle = Path(os.environ.get("RUNNER_TEMP") or root / ".lake") / "lean-certify-bundle"
    argv = ["check", "--project", str(root), "--out", str(bundle), "--timeout", os.environ.get("IN_TIMEOUT") or "1800"]
    if os.environ.get("IN_MEMORY"):
        argv += ["--memory-gib", os.environ["IN_MEMORY"]]
    for option, values in (("--checker", names), ("--module", words("IN_MODULES")), ("--allow-axiom", policy[1:])):
        for v in values:
            argv.append(f"{option}={v}")
    if mode == "advisory":
        argv.append("--advisory")
    status = cli.main(argv + ["--", *words("IN_THEOREMS")])
    if status == 2:
        emit("GITHUB_STEP_SUMMARY", "## lean-certify: NOT CERTIFIED\n\nThe check could not be carried out. The job log says why.")
        emit("GITHUB_OUTPUT", "certified=false")
        return 2
    result = json.loads((bundle / "result.json").read_text())
    emit("GITHUB_STEP_SUMMARY", (bundle / "summary.md").read_text())
    emit("GITHUB_OUTPUT", f"certified={str(result['outcome']['certified']).lower()}\nbundle={bundle}")
    return status


if __name__ == "__main__":
    sys.exit(main())
