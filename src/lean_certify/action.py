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


def requested() -> tuple[list[str], Path]:
    names = checkers.resolve(words("IN_CHECKERS"))
    if not names:
        raise SetupError("name at least one checker")
    return names, Path(os.environ.get("IN_DIRECTORY") or ".").absolute()


def install() -> int:
    """A checker that cannot be installed is reported by `check` as NOT_RUN, so this goes on."""
    names, root = requested()
    failed = [n for n in names if cli.main(["doctor", "--project", str(root), "--install", n]) == 2]
    if cli.main(["doctor", "--project", str(root), "--install", "exporter"]) == 2:
        failed.append("exporter")
    emit("GITHUB_OUTPUT", f"complete={str(not failed).lower()}")
    return 0


def check() -> int:
    names, root = requested()
    mode, policy = os.environ.get("IN_MODE", "required"), words("IN_POLICY")
    if mode not in ("required", "advisory"):
        raise SetupError(f"mode is `required` or `advisory`, not {mode!r}")
    if policy[:1] != ["standard"]:
        raise SetupError("axiom-policy begins with `standard`")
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
    for w in result.get("warnings", ()):
        print("::warning title=lean-certify::" + w.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))
    emit("GITHUB_OUTPUT", f"certified={str(result['outcome']['certified']).lower()}\nbundle={bundle}")
    return status


def main(step: str) -> int:
    try:
        return {"install": install, "check": check}[step]()
    except SetupError as e:
        print(f"lean-certify: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
