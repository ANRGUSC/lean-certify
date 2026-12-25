"""Command line."""

from __future__ import annotations

import argparse
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from . import SetupError, __version__, certify, checkers, report
from .export import Export, ExportError
from .project import Project, Selection
from .runner import physical_memory

EXIT = "exit status: 0 certified (or advisory mode), 1 not certified, 2 the request could not be carried out"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lean-certify", description="Certify Lean 4 theorems with independent proof checkers.", epilog=EXIT)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, help, fn, **kw):
        s = sub.add_parser(name, help=help, description=help, epilog=EXIT, fromfile_prefix_chars="@", **kw)
        s.set_defaults(run=fn)
        return s

    def selection(s):
        s.add_argument("theorems", nargs="*", metavar="THEOREM", help="full names, or @FILE with one name a line (default: every theorem of the project)")
        s.add_argument("--module", action="append", default=[], metavar="M", help="take the theorems of this module (repeatable)")
        s.add_argument("--project", type=Path, default=Path("."), metavar="DIR", help="the Lean project (default: here)")

    def policy(s):
        s.add_argument("--allow-axiom", action="append", default=[], metavar="A", help="also allow this axiom; the result is then conditional on it")

    def source(s):
        s.add_argument("--export", type=Path, metavar="FILE", help="use this export instead of making one")

    def limits(s):
        s.add_argument("--timeout", type=float, default=3600, metavar="S", help="seconds for each checker (default: 3600)")
        s.add_argument("--memory-gib", type=float, metavar="G", help="resident memory for each checker (default: 90%% of this computer's)")

    def which(s):
        s.add_argument("--checker", action="append", default=[], metavar="C", help=f"{', '.join(checkers.CHECKERS)} (repeatable; default: doppio)")
        s.add_argument("--all", action="store_true", help="use every known checker")

    s = add("check", "Export the selected theorems, audit them and run the checkers.", cmd_check)
    selection(s), source(s), which(s), policy(s), limits(s)
    s.add_argument("--out", type=Path, metavar="DIR", help="evidence bundle (default: .lake/lean-certify in the project)")
    s.add_argument("--advisory", action="store_true", help="exit 0 whatever the verdict, and still say what it is")

    s = add("audit", "Show the axioms behind each selected theorem, without running a checker.", cmd_audit)
    selection(s), source(s), policy(s)

    s = add("export", "Write an export of the selected theorems and confirm that it is complete.", cmd_export)
    selection(s)
    s.add_argument("-o", "--output", type=Path, required=True, metavar="FILE")

    s = add("report", "Print the Markdown summary of a bundle.", cmd_report)
    s.add_argument("bundle", type=Path)

    s = add("reproduce", "Run a bundle's checkers again on its export. Needs no Lean project.", cmd_reproduce)
    s.add_argument("bundle", type=Path)
    s.add_argument("--checker", action="append", default=[], metavar="C", help="run these instead of the bundle's")
    limits(s)

    s = add("doctor", "Show what is installed, or install pinned checkers.", cmd_doctor)
    s.add_argument("--install", nargs="+", metavar="C", help=f"{', '.join(checkers.CHECKERS)}, exporter (lean4export, only for Lean before 4.35)")
    s.add_argument("--project", type=Path, default=Path("."), metavar="DIR")
    return p


def _memory(args) -> int:
    if args.timeout <= 0 or (args.memory_gib is not None and args.memory_gib <= 0):
        raise SetupError("Limits must be positive.")
    return int(args.memory_gib * 2**30) if args.memory_gib else physical_memory() * 9 // 10


def _gather(args, work: Path, allowed: list[str], keep_log: Path | None):
    """Selection, export and audit, shared by check, audit and export."""
    given = getattr(args, "export", None)
    if given is not None and not given.is_file():
        raise SetupError(f"There is no export {given}.")
    project = None
    try:
        project = Project(args.project)
    except SetupError:
        if given is None:
            raise
    names = [n.strip() for n in args.theorems if n.strip()]
    facts = {"source": {"url": None, "commit": None, "dirty": None, "directory": None},
             "toolchain": {"lean_toolchain": None, "lean_version": None}}
    export_file, problem, who = work / "export.ndjson", None, {"name": None, "origin": None, "commit": None}
    if project:
        facts = {"source": project.source(),
                 "toolchain": {"lean_toolchain": project.toolchain, "lean_version": project.lean_version()}}
        sel = project.select(names, args.module, work)
        wanted = certify.wanted_from_build(sel)
    else:
        if not names:
            raise SetupError("Outside a Lean project, name the theorems that the export should prove.")
        sel = Selection(modules=args.module)
        wanted = certify.wanted_by_name(names)
    if given is not None:
        shutil.copyfile(given, export_file)
        who = {"name": None, "origin": "given with --export", "commit": None}
    elif sel.theorems:
        log = work / "exporter.stderr.txt"
        who, problem = project.export(sel, export_file, log, 3600)
        if problem:
            problem = certify.redact(problem, [project.root])
        if keep_log is not None and log.exists() and log.stat().st_size:
            certify.redact_file(log, [project.root])
            shutil.copyfile(log, keep_log)
    export = None
    if export_file.exists() and not problem:
        try:
            export = Export.read(export_file)
        except ExportError as e:
            problem = f"the export cannot be audited: {e}"
    rows = certify.judge_theorems(export, wanted, allowed)
    problem = problem or certify.coverage_problem(rows, sel.problems)
    return project, facts, sel, export, export_file, who, rows, problem


def cmd_check(args) -> int:
    names = checkers.resolve(list(checkers.CHECKERS) if args.all else args.checker or checkers.DEFAULT)
    allowed, memory = certify.allowed_axioms(args.allow_axiom), _memory(args)
    with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
        log = Path(t) / "log"
        project, facts, sel, export, export_file, who, rows, problem = _gather(args, Path(t), allowed, log)
        default = (project.root / ".lake/lean-certify") if project else Path("lean-certify-bundle")
        bundle = certify.open_bundle(args.out or default)
        if log.exists():
            shutil.copyfile(log, bundle / "exporter.stderr.txt")
        runs = certify.run_checks(names, export, export_file, problem, bundle, args.timeout, memory)
        source = facts["source"]
        steps = ["lean-certify doctor --install " + " ".join(names), "lean-certify reproduce BUNDLE"]
        if project and source["url"] and source["commit"]:
            select = [f"--module {shlex.quote(m)}" for m in args.module] + [shlex.quote(n) for n in args.theorems[:20]]
            if len(args.theorems) > 20:
                select.append("... (all names are in result.json)")
            steps += ["# or from the source:", f"git clone {source['url']} project && cd project && git checkout {source['commit']}",
                      f"cd {shlex.quote(source['directory'])} && lake build && lean-certify check "
                      + " ".join([f"--checker {n}" for n in names] + [f"--allow-axiom {shlex.quote(a)}" for a in allowed] + select)]
        result = certify.new_result(
            mode="advisory" if args.advisory else "required", project_facts=facts, export=export,
            export_facts={"problem": problem, "modules": sel.modules, "exporter": who}, rows=rows, allowed=allowed,
            declared_axioms=sel.declared_axioms, auxiliary=sel.auxiliary, runs=runs, reproduce=steps,
            warnings=certify.empty_modules(args.module, args.theorems, rows),
            elaborated=project is not None and bool(sel.theorems) and not sel.problems)
        if project and (project.root / "lake-manifest.json").exists():
            shutil.copyfile(project.root / "lake-manifest.json", bundle / "lake-manifest.json")
        certify.write_bundle(result, bundle, export_file if export else None, report.markdown(result))
    _print(result)
    print(f"Evidence: {bundle}")
    return 0 if result["outcome"]["certified"] or args.advisory else 1


def _print(result: dict):
    for r in result["checkers"]:
        took = f"  {r['wall_seconds']:.2f} s" if r["wall_seconds"] is not None else ""
        print(f"{r['name']:<10} {r['verdict']}{took}")
    print(report.headline(result))
    for reason in result["outcome"]["reasons"]:
        print(f"  - {reason}")
    for w in result.get("warnings", ()):
        print(f"Warning: {w}.")


def cmd_audit(args) -> int:
    allowed = certify.allowed_axioms(args.allow_axiom)
    with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
        *_, rows, problem = _gather(args, Path(t), allowed, None)
    for r in rows:
        mark = "ok  " if r["policy_compliant"] else "FAIL"
        listed = ", ".join(a["name"] + ("" if a["class"] == "standard" else f" [{a['class']}]") for a in r["axioms"])
        print(f"{mark} {r['name']}: {listed or ('no axioms' if r['in_export'] == 'theorem' else r['in_export'])}")
    good = sum(r["policy_compliant"] for r in rows)
    print(f"{good} of {len(rows)} theorems are within the axiom policy. No checker has run.")
    if problem:
        print(f"Incomplete: {problem}")
    return 0 if rows and good == len(rows) and not problem else 1


def cmd_export(args) -> int:
    with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
        *_, export, export_file, _who, rows, problem = _gather(args, Path(t), [], None)
        if problem or export is None:
            print(f"EXPORT_FAILED: {problem}", file=sys.stderr)
            return 1
        shutil.copyfile(export_file, args.output)
    print(f"{args.output}: {len(rows)} theorems, {export.records} declarations, SHA-256 {export.sha256}")
    return 0


def cmd_report(args) -> int:
    result = certify.read_bundle(args.bundle)
    print(report.markdown(result))
    return 0


def cmd_reproduce(args) -> int:
    old = certify.read_bundle(args.bundle)
    names = checkers.resolve(args.checker or [r["name"] for r in old["checkers"]])
    memory, allowed = _memory(args), old["axiom_policy"]["also_allowed"]
    if old["export"]["sha256"] is None:
        raise SetupError("The bundle holds no export: " + str(old["export"]["problem"]))
    with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
        export_file = Path(t) / "export.ndjson"
        export = certify.unpack_export(args.bundle, old, export_file)
        wanted = [{"key": certify._key(r["name"]), "name": r["name"], "module": r["module"], "statement": r["statement"], "generated": r["generated"],
                   "digest": r["statement_digest"] if r["statement_match"] == "MATCH" else None} for r in old["theorems"]]
        rows = certify.judge_theorems(export, wanted, allowed)
        problem = old["export"]["problem"] or certify.coverage_problem(rows, [])
        logs = Path(t) / "logs"
        logs.mkdir()
        runs = certify.run_checks(names, export, export_file, problem, logs, args.timeout, memory)
    new = {**old, "theorems": rows, "checkers": runs, "export": {**old["export"], "problem": problem}}
    new["outcome"] = certify.outcome(new)
    _print(new)
    before = {r["name"]: r for r in old["checkers"]}
    same = [r["axioms"] for r in rows] == [r["axioms"] for r in old["theorems"]]
    if not same:
        print("The recorded axioms differ from the ones in the export.")
    for r in runs:
        was = before.get(r["name"])
        if r["verdict"] == "NOT_RUN":
            same = False
        if was is None:
            print(f"{r['name']} was not part of the bundle.")
            continue
        if was["verdict"] != r["verdict"]:
            same = False
            print(f"{r['name']}: the bundle records {was['verdict']}, this run gave {r['verdict']}.")
        if was["commit"] != r["commit"]:
            print(f"{r['name']}: the bundle used commit {was['commit']}, this run {r['commit']}.")
            same = False
    print("Reproduced." if same else "NOT reproduced.")
    print("The statements are compared with the digests in the bundle, not with a build.")
    return 0 if same and new["outcome"]["certified"] else 1


def cmd_doctor(args) -> int:
    failed = False
    if args.install:
        wanted = [n for n in args.install if n != "exporter"]
        for name in checkers.resolve(wanted):
            if checkers.identity(checkers.checker_home(name), checkers.PINS["checkers"][name].get("sha256"))[0]:
                print(f"{name} is already installed.")
            else:
                checkers.install(name)
        if "exporter" in args.install:
            project = Project(args.project)
            if project.exporter() is None:
                checkers.install_exporter(project.toolchain)
    try:
        project = Project(args.project)
        print(f"project    {project.root}\ntoolchain  {project.toolchain}")
        found = project.exporter()
        print(f"exporter   {found[1]['name']}, {found[1]['origin']}" if found else f"exporter   MISSING. {project.missing_exporter()}")
        built = project.built_modules()
        print(f"built      {len(built)} modules" if built else "built      nothing. Run: lake build")
        failed = found is None or not built
    except SetupError as e:
        print(f"project    {e}")
    ready = 0
    for name, c in checkers.CHECKERS.items():
        pin = checkers.PINS["checkers"][name]
        receipt, why = checkers.identity(checkers.checker_home(name), pin.get("sha256"))
        ready += receipt is not None
        state = f"ready, SHA-256 {receipt['sha256'][:16]}..." if receipt else f"{why}. Run: lean-certify doctor --install {name}"
        print(f"{name:<10} {state} (commit {pin['commit'][:12]}, lineage {pin['lineage']})")
    return 1 if failed or not ready else 0


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except SetupError as e:
        print(f"lean-certify: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
