"""Adapters for independent checkers, and their pinned installations."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.request
from importlib.resources import files
from pathlib import Path

from . import SetupError
from .runner import run

VERDICTS = ("ACCEPTED", "REJECTED", "DECLINED", "UNSUPPORTED", "EXPORT_FAILED", "TIMEOUT",
            "RESOURCE_LIMIT", "CHECKER_ERROR", "NOT_RUN")
PINS = json.loads(files(__package__).joinpath("pins.json").read_text())


def cache_root() -> Path:
    if os.environ.get("LEAN_CERTIFY_HOME"):
        return Path(os.environ["LEAN_CERTIFY_HOME"]).absolute()
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache").absolute() / "lean-certify"


def sha256_file(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def clean_env(**extra) -> dict:
    """Checkers see no part of the user's environment beyond what a program needs to start."""
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", **extra}


# ---- installation


def _call(cmd, cwd: Path, env=None):
    print("+ " + " ".join(map(str, cmd)), flush=True)
    try:
        subprocess.run(cmd, cwd=cwd, env=env, check=True)
    except FileNotFoundError:
        need = {"lake": "Lean's elan (https://github.com/leanprover/elan)",
                "cargo": "Rust (https://rustup.rs)"}.get(cmd[0], cmd[0])
        raise SetupError(f"`{cmd[0]}` was not found. Install {need} and run this again.") from None
    except subprocess.CalledProcessError as e:
        raise SetupError(f"`{' '.join(map(str, cmd))}` failed with status {e.returncode}.") from None


def _fetch(source: str, commit: str, dest: Path):
    _call(["git", "init", "-q", "."], dest)
    _call(["git", "-c", "protocol.version=2", "fetch", "-q", "--depth", "1", source, commit], dest)
    _call(["git", "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], dest)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dest, capture_output=True, text=True).stdout.strip()
    if head != commit:
        raise SetupError(f"{source} gave commit {head}, not the pinned {commit}.")


def _place(binary: Path, home: Path, receipt: dict):
    """Move a finished build into the cache in one step."""
    home.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=home.parent, prefix=".new-"))
    shutil.copyfile(binary, tmp / "bin")
    (tmp / "bin").chmod(0o755)
    receipt["sha256"] = sha256_file(tmp / "bin")
    (tmp / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    if home.exists():
        shutil.rmtree(home)
    tmp.chmod(0o755)
    tmp.rename(home)


def _tool_version(cmd, cwd) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else "unknown"


def _build(source, commit, command, build_dir, product, home: Path, version_cmd, toolchain=None):
    # Compilers write the path into the program. A path that does not vary gives builds that can be compared.
    tree = cache_root() / f"build-{home.name}"
    shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir(parents=True)
    try:
        _fetch(source, commit, tree)
        env = dict(os.environ)
        env.pop("RUSTFLAGS", None)
        if toolchain:
            (tree / "lean-toolchain").write_text(toolchain + "\n")
        _call(command, tree / build_dir, env)
        _place(tree / product, home, {
            "source": source, "commit": commit, "build": command,
            "built_with": _tool_version(version_cmd, tree / build_dir)})
    finally:
        shutil.rmtree(tree, ignore_errors=True)


def checker_home(name: str) -> Path:
    return cache_root() / f"{name}-{PINS['checkers'][name]['commit'][:12]}"


def install(name: str):
    pin = PINS["checkers"][name]
    home = checker_home(name)
    if "download" in pin:
        with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
            target = Path(t) / "download"
            print(f"+ download {pin['download']}", flush=True)
            try:
                with urllib.request.urlopen(pin["download"], timeout=120) as r, open(target, "wb") as f:
                    shutil.copyfileobj(r, f)
            except OSError as e:
                raise SetupError(f"The download of {name} failed: {e}") from None
            got = sha256_file(target)
            if got != pin["sha256"]:
                raise SetupError(f"The download of {name} has SHA-256 {got}, not the pinned {pin['sha256']}.")
            _place(target, home, {"source": pin["source"], "commit": pin["commit"], "build": None,
                                  "built_with": None})
    else:
        version = ["lean", "--version"] if pin["build"][0] == "lake" else ["rustc", "--version"]
        _build(pin["source"], pin["commit"], pin["build"], pin["build_dir"], pin["product"], home, version)


def exporter_home(tag: str) -> Path:
    return cache_root() / f"lean4export-{tag}"


def install_exporter(toolchain: str):
    tag = toolchain.rsplit(":", 1)[-1]
    commit = PINS["exporter"]["tags"].get(tag)
    if commit is None:
        raise SetupError(f"No pinned lean4export tag matches {toolchain}. Lean 4.35.0 and later bring their own exporter.")
    _build(PINS["exporter"]["source"], commit, ["lake", "build", "lean4export"], ".",
           ".lake/build/bin/lean4export", exporter_home(tag), ["lean", "--version"], toolchain)


def identity(home: Path, expect_sha: str | None = None) -> tuple[dict | None, str | None]:
    """The receipt of an installation, or the reason why it must not be used."""
    try:
        receipt = json.loads((home / "receipt.json").read_text())
        actual = sha256_file(home / "bin")
    except (OSError, ValueError):
        return None, "is not installed"
    if actual != receipt.get("sha256") or (expect_sha and actual != expect_sha):
        return None, "is installed, but its executable is not the one that was installed or pinned"
    return receipt, None


# ---- adapters


class Checker:
    """One checker: when it can run, how it is called, and what its statuses mean.

    `statuses` holds the exit statuses that the checker's own documentation defines. An
    acceptance also needs the line that the checker prints with it."""

    name = ""
    statuses: dict[int, str] = {}
    accept_line = re.compile(r"")
    documented_in = ""

    def __init__(self):
        self.pin = PINS["checkers"][self.name]

    def unsupported(self, export) -> str | None:
        if not any(export.format_version().startswith(v + ".") for v in self.pin["formats"]):
            return (f"{self.name} at the pinned commit reads export formats {', '.join(self.pin['formats'])}; "
                    f"this export has format {export.format_version() or 'unknown'}")
        return None

    def prepare(self, workdir: Path, evidence: Path):
        """Write what the checker reads besides the export."""

    def arguments(self, export) -> list[str]:
        return ["export.ndjson"]

    def env(self) -> dict:
        return {}

    reads_stdin = False

    def contradiction(self, stdout: str, export) -> str | None:
        """Why the output does not support the acceptance that the status claims."""
        return None if self.accept_line.search(stdout) else "exit status 0 without the line that goes with an acceptance"

    def verdict(self, r, output: str, export) -> tuple[str, str | None]:
        if r.limit_hit == "time":
            return "TIMEOUT", None
        if r.limit_hit == "memory":
            return "RESOURCE_LIMIT", "resident memory went over the limit"
        if r.limit_hit == "output":
            return "CHECKER_ERROR", "the output went over 64 MiB"
        if r.signal:
            hint = "; the system may have run out of memory" if r.signal == "SIGKILL" else ""
            return "CHECKER_ERROR", f"ended by {r.signal}{hint}"
        v = self.statuses.get(r.exit_status)
        if v is None:
            return "CHECKER_ERROR", f"exit status {r.exit_status} is not documented"
        if v == "ACCEPTED":
            problem = self.contradiction(output, export)
            if problem:
                return "CHECKER_ERROR", problem
        return v, None


class Doppio(Checker):
    name = "doppio"
    documented_in = "README.md, section 'Use it'"
    statuses = {0: "ACCEPTED", 1: "REJECTED", 2: "DECLINED", 3: "RESOURCE_LIMIT", 125: "CHECKER_ERROR"}
    accept_line = re.compile(r"^verdict 0$", re.M)

    # checker/start/README.md: 21 GiB is the usual value and 263 the largest useful one.
    def _work_gib(self, export) -> int | None:
        need = export.size // 2**30 + 1
        return None if need <= 21 else need

    def unsupported(self, export):
        if platform.system() != "Linux" or platform.machine() != "x86_64":
            return "Doppio runs on x86-64 Linux only"
        if (self._work_gib(export) or 0) > 263:
            return "the export is larger than Doppio can read"
        return super().unsupported(export)

    def arguments(self, export):
        n = self._work_gib(export)
        return ["export.ndjson"] + (["--work-gib", str(n)] if n else [])


class ConLeche(Checker):
    name = "con-leche"
    documented_in = "OVERVIEW.md, section 'Exit codes'"
    statuses = {0: "ACCEPTED", 1: "REJECTED", 2: "DECLINED", 3: "CHECKER_ERROR"}
    accept_line = re.compile(r"^con-leche: accepted (\d+) declarations \(--verified\)$", re.M)

    def arguments(self, export):
        return ["--verified", f"--jobs={min(os.cpu_count() or 1, 8)}", "--", "export.ndjson"]

    def contradiction(self, stdout, export):
        m = self.accept_line.search(stdout)
        if not m:
            return super().contradiction(stdout, export)
        if int(m[1]) != export.records:
            return f"it accepted {m[1]} declarations, but the export holds {export.records}"
        return None


class Leap(Checker):
    name = "leap"
    documented_in = "kernel/README.md, section 'Standalone checker'"
    # Status 2 covers both unsupported features and the checker's own resource limits.
    statuses = {0: "ACCEPTED", 1: "REJECTED", 2: "DECLINED", 3: "CHECKER_ERROR"}
    accept_line = re.compile(r"^checked \d+ declaration groups", re.M)
    reads_stdin = True

    def unsupported(self, export):
        # On exports of older versions leap rejected valid theorems or ran out of resources (docs/checkers.md).
        version = str(export.meta.get("lean", {}).get("version", ""))
        m = re.match(r"(\d+)\.(\d+)", version)
        low = self.pin["lean_from"]
        if not m or [int(m[1]), int(m[2])] < low:
            return f"leap documents support from Lean {low[0]}.{low[1]} on; this export is from Lean {version or 'unknown'}"
        return super().unsupported(export)

    def arguments(self, export):
        return []

    def env(self):
        return {"KERNEL_THREADS": str(min(os.cpu_count() or 1, 8))}


class Nanoda(Checker):
    name = "nanoda"
    documented_in = "README.md, section 'Configuration options', and src/main.rs"
    # It panics (101) on a type error. Status 1 is any other error, such as an axiom that is not permitted.
    statuses = {0: "ACCEPTED", 1: "DECLINED", 101: "REJECTED"}
    accept_line = re.compile(r"^Checked (\d+) declarations with no errors$", re.M)
    config = {"export_file_path": "export.ndjson", "use_stdin": False, "permitted_axioms": ["propext", "Classical.choice", "Quot.sound"],
              "unpermitted_axiom_hard_error": True, "nat_extension": True, "string_extension": True,
              "stack_size_bytes": 2**30, "print_success_message": True, "print_axioms": False}

    def prepare(self, workdir, evidence):
        text = json.dumps(self.config | {"num_threads": min(os.cpu_count() or 1, 8)}, indent=1) + "\n"
        (workdir / "nanoda.json").write_text(text)
        (evidence / "nanoda.json").write_text(text)

    def arguments(self, export):
        return ["nanoda.json"]

    def contradiction(self, stdout, export):
        m = self.accept_line.search(stdout)
        if m and int(m[1]) < export.records:  # it also counts constructors and recursors
            return f"it accepted {m[1]} declarations, but the export holds at least {export.records}"
        return super().contradiction(stdout, export)


CHECKERS = {c.name: c for c in (Doppio, ConLeche, Leap, Nanoda)}
DEFAULT = ["doppio"]


def resolve(names) -> list[str]:
    out = []
    for n in names:
        if n not in CHECKERS:
            raise SetupError(f"Unknown checker `{n}`. Known checkers: {', '.join(CHECKERS)}.")
        if n not in out:
            out.append(n)
    return out


def check(name: str, export, workdir: Path, evidence: Path, timeout: float, memory: int, blocked: str | None) -> dict:
    """Run one checker on `workdir/export.ndjson`. `blocked` says why no checker may run."""
    c = CHECKERS[name]()
    pin = c.pin
    rec = {
        "name": name, "lineage": pin["lineage"], "source": pin["source"], "commit": pin["commit"],
        "sha256": None, "built_with": None, "verdict": "NOT_RUN", "diagnostic": None, "command": None,
        "exit_status": None, "signal": None, "wall_seconds": None, "cpu_seconds": None, "peak_rss_bytes": None,
        "limits": {"wall_seconds": timeout, "resident_bytes": memory}, "stdout": None, "stderr": None,
    }
    receipt, missing = identity(checker_home(name), pin.get("sha256"))
    if receipt:
        rec["sha256"], rec["built_with"] = receipt["sha256"], receipt.get("built_with")
    if blocked:
        return rec | {"verdict": "EXPORT_FAILED", "diagnostic": blocked}
    if missing:
        return rec | {"diagnostic": f"{name} {missing}. Run: lean-certify doctor --install {name}"}
    if receipt["commit"] != pin["commit"]:
        return rec | {"diagnostic": f"the installed {name} is not from the pinned commit"}
    reason = c.unsupported(export)
    if reason:
        return rec | {"verdict": "UNSUPPORTED", "diagnostic": reason}
    args = c.arguments(export)
    rec["command"] = " ".join([name, *args]) + (" < export.ndjson" if c.reads_stdin else "")
    out, err = evidence / f"{name}.stdout.txt", evidence / f"{name}.stderr.txt"
    c.prepare(workdir, evidence)
    try:
        r = run([str(checker_home(name) / "bin"), *args], cwd=workdir, stdout=out, stderr=err, timeout=timeout,
                memory=memory, env=clean_env(**c.env()), stdin=workdir / "export.ndjson" if c.reads_stdin else None)
    except OSError as e:
        return rec | {"verdict": "CHECKER_ERROR", "diagnostic": f"cannot start: {e.strerror}"}
    text = out.read_text(errors="replace") + "\n" + err.read_text(errors="replace")
    verdict, diagnostic = c.verdict(r, text, export)
    return rec | {
        "verdict": verdict, "diagnostic": diagnostic, "exit_status": r.exit_status, "signal": r.signal,
        "wall_seconds": r.wall_seconds, "cpu_seconds": r.cpu_seconds, "peak_rss_bytes": r.peak_rss_bytes,
        "stdout": out.name, "stderr": err.name,
    }
