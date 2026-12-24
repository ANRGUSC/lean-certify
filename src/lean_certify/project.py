"""Find a Lean project, ask its build what it proves, and export that."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from importlib.resources import as_file, files
from pathlib import Path

from . import SetupError, checkers
from .export import Export, ExportError
from .runner import physical_memory, run


@dataclass
class Selection:
    modules: list[str]
    theorems: list[dict] = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)
    auxiliary: int = 0
    declared_axioms: list[str] = field(default_factory=list)
    skipped_modules: list[str] = field(default_factory=list)
    reference: Export | None = None


def _git(root: Path, *args) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def public_url(url: str | None) -> str | None:
    """A remote URL without credentials; None for a path on this computer."""
    if not url:
        return None
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$", url)
    if m:
        return f"https://{m[1]}/{m[2].removesuffix('.git')}"
    m = re.match(r"^(https?)://(?:[^/@]*@)?([^?#]+)", url)
    return f"{m[1]}://{m[2].removesuffix('.git')}" if m else None


class Project:
    def __init__(self, start: Path):
        start = start.absolute()
        for d in (start, *start.parents):
            if (d / "lakefile.toml").exists() or (d / "lakefile.lean").exists():
                self.root = d
                break
        else:
            raise SetupError(f"No lakefile.toml or lakefile.lean in {start} or above it. Run this inside a Lean project.")
        tc = next((d / "lean-toolchain" for d in (self.root, *self.root.parents) if (d / "lean-toolchain").exists()), None)
        if tc is None:
            raise SetupError("The project has no lean-toolchain file.")
        self.toolchain = tc.read_text().strip()
        self.version: str | None = None

    # ---- facts

    def lake(self, *args, **kw) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(["lake", *args], cwd=self.root, capture_output=True, text=True, **kw)
        except FileNotFoundError:
            raise SetupError("`lake` was not found. Install elan (https://github.com/leanprover/elan).") from None

    def lean_version(self) -> str:
        if self.version is None:
            r = self.lake("env", "lean", "--version")
            if r.returncode:
                raise SetupError("`lake env lean --version` failed:\n" + r.stderr.strip()[-2000:])
            self.version = r.stdout.strip()
        return self.version

    def source(self) -> dict:
        root = _git(self.root, "rev-parse", "--show-toplevel")
        sub = os.path.relpath(self.root, root) if root else "."
        status = _git(self.root, "status", "--porcelain")
        return {"url": public_url(_git(self.root, "remote", "get-url", "origin")),
                "commit": _git(self.root, "rev-parse", "HEAD"),
                "dirty": bool(status) if status is not None else None, "directory": sub}

    def built_modules(self) -> list[str]:
        """Modules of this package (not of its dependencies) with an .olean file."""
        for lib in (self.root / ".lake/build/lib/lean", self.root / ".lake/build/lib"):
            if lib.is_dir():
                return sorted(".".join(_component(p) for p in f.relative_to(lib).with_suffix("").parts)
                              for f in lib.rglob("*.olean"))
        return []

    def exporter(self) -> tuple[Path, dict] | None:
        r = self.lake("env", "lean", "--print-prefix")
        bundled = Path(r.stdout.strip()) / "bin" / "leanexport"
        if r.returncode == 0 and bundled.exists():
            return bundled, {"name": "leanexport", "origin": f"bundled with {self.toolchain}", "commit": None}
        tag = self.toolchain.rsplit(":", 1)[-1]
        home = checkers.exporter_home(tag)
        receipt, _ = checkers.identity(home)
        if receipt:
            return home / "bin", {"name": "lean4export", "origin": receipt["source"], "commit": receipt["commit"]}
        return None

    def missing_exporter(self) -> str:
        tag = self.toolchain.rsplit(":", 1)[-1]
        if tag in checkers.PINS["exporter"]["tags"]:
            return f"{self.toolchain} does not include an exporter. Run: lean-certify doctor --install exporter"
        return (f"{self.toolchain} does not include `leanexport` (Lean 4.35.0 and later do), "
                "and no lean4export tag with export format 3.1 is pinned for it.")

    # ---- asking the build

    def _probe(self, request: dict, work: Path) -> dict | Export:
        (work / "request.json").write_text(json.dumps(request))
        out = work / "probe.ndjson"
        with as_file(files(__package__).joinpath("Probe.lean")) as probe:
            r = self.lake("env", "lean", "--run", str(probe), str(work / "request.json"), str(out))
        if r.returncode or "PANIC" in r.stderr:
            raise SetupError("The built project could not be read:\n" + (r.stderr or r.stdout).strip()[-3000:])
        try:
            return Export.read(out, partial=True)
        except ExportError as e:
            raise SetupError(f"The probe wrote an incomplete answer: {e}") from None

    def fresh(self, modules: list[str]) -> str | None:
        """Why the build does not match the source; None if it does."""
        r = self.lake("build", "--no-build", *(f"+{m}" for m in modules))
        if r.returncode == 0:
            return None
        return (r.stdout + r.stderr).strip()[-2000:] or f"status {r.returncode}"

    def select(self, theorems: list[str], modules: list[str], work: Path) -> Selection:
        pool = modules or self.built_modules()
        if not pool:
            raise SetupError("The project has no built modules. Run: lake build")
        rows = self._probe({"mode": "locate", "modules": pool, "theorems": theorems}, work).probe["modules"]
        unbuilt = [r["module"] for r in rows if not r["built"]]
        if unbuilt:
            raise SetupError(f"Not built: {', '.join(unbuilt)}. Run: lake build {' '.join('+' + m for m in unbuilt)}")
        skipped = []
        if theorems and not modules:
            found = [r["module"] for r in rows if r["declares"]]
            missing = set(theorems) - {n for r in rows for n in r["declares"]}
            # A `module` file keeps its private names in a second file, so it stays a candidate.
            chosen = [r["module"] for r in rows if r["module"] in found or (missing and r["hidden"])]
            chosen = chosen or [r["module"] for r in rows if r["theorems"]][:1] or pool[:1]
        elif modules:
            chosen = modules
        else:
            chosen = [r["module"] for r in rows if r["theorems"] or r["hidden"]]
            skipped = [r["module"] for r in rows if r["module"] not in chosen]
            if not chosen:
                return Selection(modules=[], skipped_modules=skipped)
        stale = self.fresh(chosen)
        if stale:
            raise SetupError("The build does not match the source. Run `lake build` for "
                             f"{', '.join(chosen[:8])}{' ...' if len(chosen) > 8 else ''}. Lake says:\n{stale}")
        ref = self._probe({"mode": "describe", "modules": chosen, "theorems": theorems}, work)
        p = ref.probe
        return Selection(chosen, p["theorems"], p["problems"], p["auxiliary_theorems"], p["declared_axioms"], skipped, ref)

    def export(self, sel: Selection, out: Path, log: Path, timeout: float) -> tuple[dict, str | None]:
        """Write the export; return the exporter's identity and the reason if it failed."""
        found = self.exporter()
        if found is None:
            return {"name": None, "origin": None, "commit": None}, self.missing_exporter()
        path, who = found
        bad = [t["name"] for t in sel.theorems if not t["exportable"]]
        if bad:
            return who, f"the exporter cannot be asked for these names: {', '.join(bad[:5])}"
        cmd = ["lake", "env", str(path), *sel.modules, "--", *(t["name"] for t in sel.theorems)]
        try:
            r = run(cmd, cwd=self.root, stdout=out, stderr=log, timeout=timeout, memory=physical_memory(),
                    output_limit=None)
        except OSError as e:
            return who, f"cannot start the exporter: {e.strerror}"
        err = log.read_text(errors="replace")
        if r.limit_hit or r.exit_status != 0:
            return who, f"{who['name']} ended with {r.limit_hit or r.signal or r.exit_status}: {err.strip()[-500:]}"
        # It also exits 0 after "Constant ... not found in environment".
        if "PANIC" in err:
            return who, f"{who['name']} reported an error and still exited 0: {err.strip()[:500]}"
        return who, None


def _component(part: str) -> str:
    return part if re.fullmatch(r"[^\W\d][\w'!?]*", part) else f"«{part}»"
