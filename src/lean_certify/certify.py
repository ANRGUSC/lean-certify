"""From a selection and an export to a result that says no more than was checked."""

from __future__ import annotations

import datetime
import gzip
import json
import os
import re
import shutil
import tempfile
from importlib.resources import files
from pathlib import Path

from . import SCHEMA_VERSION, SetupError, __version__, checkers
from .export import STANDARD_AXIOMS, Export, ExportError, axiom_class, kind_name, parse_name, show
from .project import Selection

SCHEMA = json.loads(files(__package__).joinpath("result.schema.json").read_text())

NOT_ASSESSED = [
    "Whether each statement says what its authors mean by it.",
    "Whether a definition matches the program, machine or document that it models.",
    "Unsafe and partial definitions: they are not exported, and no theorem can depend on their bodies.",
]


def allowed_axioms(extra) -> list[str]:
    out = []
    for text in extra:
        try:
            name = show(parse_name(text))
        except ValueError as e:
            raise SetupError(str(e)) from None
        if axiom_class(name) == "sorry":
            raise SetupError("`sorryAx` stands for a missing proof and cannot be allowed.")
        if name not in STANDARD_AXIOMS and name not in out:
            out.append(name)
    return sorted(out)


def judge_theorems(export: Export | None, wanted: list[dict], allowed: list[str]) -> list[dict]:
    """`wanted`: name, module, statement, and the digest of the statement in the build (or None)."""
    rows = []
    for w in wanted:
        d = export.lookup(w["key"]) if export else None
        kind = kind_name(d) if export else "missing"
        digest = d.meaning.hex() if d is not None and d.kind == "thm" else None
        if digest is None:
            match = "NOT_COMPARED"
        elif w["digest"] is None:
            match = "NOT_COMPARED"
        else:
            match = "MATCH" if digest == w["digest"] else "MISMATCH"
        axioms = [{"name": a, "class": axiom_class(a), "allowed": a in STANDARD_AXIOMS or a in allowed}
                  for a in sorted(d.axioms)] if d is not None else []
        rows.append({
            "name": w["name"], "module": w["module"], "statement": w["statement"], "generated": w.get("generated", False),
            "in_export": kind, "statement_digest": digest, "statement_match": match, "axioms": axioms,
            "policy_compliant": d is not None and d.kind == "thm" and all(a["allowed"] for a in axioms),
        })
    return rows


def wanted_from_build(sel: Selection) -> list[dict]:
    ref = sel.reference
    out = []
    for t in sel.theorems:
        d = ref.decls[t["id"]]
        out.append({"key": ref.names[t["id"]], "name": t["name"], "module": t["module"],
                    "statement": t["statement"], "digest": d.meaning.hex(), "generated": t["generated"]})
    for p in sel.problems:
        out.append({"key": _key(p["name"]), "name": p["name"], "module": None, "statement": None, "digest": None})
    return out


def article(noun: str) -> str:
    return ("an " if noun[0] in "aeiou" else "a ") + noun


def count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _key(text: str) -> tuple:
    try:
        return parse_name(text)
    except ValueError as e:
        raise SetupError(str(e)) from None


def empty_modules(modules, theorems, rows: list[dict]) -> list[str]:
    """Warn about modules that were named as a whole and hold no theorem to select: a moved proof looks like this."""
    if theorems:
        return []
    found = {_key(r["module"]) for r in rows if r["module"]}
    return [f"{m} holds no theorem of its own, so nothing was certified for it" for m in dict.fromkeys(modules) if _key(m) not in found]


def wanted_by_name(names) -> list[dict]:
    return [{"key": _key(n), "name": n, "module": None, "statement": None, "digest": None} for n in names]


def coverage_problem(rows: list[dict], problems: list[dict]) -> str | None:
    """Why this export is not a complete export of what was asked for."""
    if problems:
        p = problems[0]
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        return f"{p['name']} {p['problem']}{more}"
    if not rows:
        return "no theorem was selected"
    for r in rows:
        if r["in_export"] != "theorem":
            what = "is missing from the export" if r["in_export"] == "missing" else f"is in the export as {article(r['in_export'])}, not as a theorem"
            return f"{r['name']} {what}"
    for r in rows:
        if r["statement_match"] == "MISMATCH":
            return f"{r['name']}: the statement in the export, or a definition it rests on, differs from the build"
    return None


def outcome(result: dict) -> dict:
    """The one place that decides. Everything it needs is in the result itself."""
    reasons = []
    rows, runs, exp = result["theorems"], result["checkers"], result["export"]
    if not rows:
        reasons.append("No theorem was selected.")
    if exp["problem"]:
        reasons.append(f"Export: {exp['problem']}.")
    if exp["sha256"] is None:
        reasons.append("There is no export.")
    absent = [r for r in rows if r["in_export"] != "theorem"]
    if absent:
        reasons.append(f"{len(absent)} of {count(len(rows), 'requested theorem')} not in the export as a theorem.")
    unmatched = [r for r in rows if r["in_export"] == "theorem" and r["statement_match"] != "MATCH"]
    if unmatched:
        reasons.append(f"{count(len(unmatched), 'statement')} not confirmed against a build, first {unmatched[0]['name']}.")
    bad = [r for r in rows if r["in_export"] == "theorem" and not r["policy_compliant"]]
    if bad:
        names = sorted({a["name"] for r in bad for a in r["axioms"] if not a["allowed"]})
        reasons.append(f"{count(len(bad), 'theorem')} using axioms outside the policy: {', '.join(names[:5])}{' ...' if len(names) > 5 else ''}.")
    if not runs:
        reasons.append("No checker was requested.")
    for r in runs:
        if r["verdict"] != "ACCEPTED":
            reasons.append(f"{r['name']}: {r['verdict']}" + (f" ({r['diagnostic']})" if r["diagnostic"] else "") + ".")
    verdicts = {r["verdict"] for r in runs}
    disagreement = {"ACCEPTED", "REJECTED"} <= verdicts
    if disagreement:
        reasons.append("DISAGREEMENT: one checker accepted and another rejected the same export.")
    used = sorted({a["name"] for r in rows for a in r["axioms"] if a["class"] != "standard"})
    return {
        "certified": not reasons, "disagreement": disagreement, "reasons": reasons,
        "conditional_on": used if not reasons else [],
        "checker_lineages": sorted({r["lineage"] for r in runs if r["verdict"] == "ACCEPTED"}),
    }


def run_checks(names, export: Export | None, export_file: Path | None, blocked: str | None, bundle: Path,
               timeout: float, memory: int) -> list[dict]:
    if export is None and not blocked:
        blocked = "no export"
    with tempfile.TemporaryDirectory(prefix="lean-certify-") as t:
        work = Path(t)
        if export_file is not None and not blocked:
            try:
                os.link(export_file, work / "export.ndjson")
            except OSError:
                shutil.copyfile(export_file, work / "export.ndjson")
        runs = [checkers.check(n, export, work, bundle, timeout, memory, blocked) for n in names]
        # Every verdict is about the bytes that were audited, or it does not count.
        if not blocked and checkers.sha256_file(work / "export.ndjson") != export.sha256:
            for r in runs:
                r.update(verdict="CHECKER_ERROR", diagnostic="the export changed while it was being checked")
    return runs


def new_result(*, mode: str, project_facts: dict, export: Export | None, export_facts: dict, rows, allowed,
               declared_axioms, auxiliary: int, warnings: list[str], runs, reproduce: list[str], elaborated: bool) -> dict:
    meta = export.meta if export else {}
    export_facts["exporter"]["version"] = meta.get("exporter", {}).get("version")
    result = {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": "lean-certify", "version": __version__},
        "created_utc": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "outcome": {},
        "source": project_facts["source"],
        "toolchain": project_facts["toolchain"],
        "export": {
            "sha256": export.sha256 if export else None, "size_bytes": export.size if export else None,
            "format_version": export.format_version() if export else None,
            "declarations": export.records if export else None,
            "lean_version": meta.get("lean", {}).get("version"), **export_facts,
        },
        "axiom_policy": {"standard": list(STANDARD_AXIOMS), "also_allowed": allowed},
        "theorems": rows,
        "auxiliary_theorems": auxiliary,
        "warnings": warnings,
        "declared_axioms": [{"name": a, "class": axiom_class(a)} for a in declared_axioms],
        "checkers": runs,
        "levels": {},
        "not_assessed": NOT_ASSESSED,
        "reproduce": reproduce,
    }
    ok = result["export"]["problem"] is None and export is not None and bool(rows)
    result["outcome"] = outcome(result)
    result["levels"] = {
        "built_by_lean": elaborated,
        "exported": ok and all(r["in_export"] == "theorem" for r in rows),
        "accepted_by_every_checker": bool(runs) and all(r["verdict"] == "ACCEPTED" for r in runs),
        "axiom_policy_met": bool(rows) and all(r["policy_compliant"] for r in rows),
        "implementation_correspondence": "not assessed",
        "end_to_end_guarantee": "not assessed",
    }
    return result


# ---- the bundle


def open_bundle(path: Path) -> Path:
    """An empty bundle directory. Only something that is a bundle is ever replaced."""
    if path.exists() and any(path.iterdir()):
        if not (path / "result.json").exists():
            raise SetupError(f"{path} exists and is not a lean-certify bundle. Choose another --out.")
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def redact(text: str, roots: list[Path]) -> str:
    for r in roots:
        text = text.replace(str(r), "<project>")
    text = text.replace(str(Path.home()), "<home>")
    return re.sub(r"/(?:home|Users)/[^/\s:]+", "<home>", text)


def redact_file(path: Path, roots: list[Path]):
    old = path.read_text(errors="replace")
    new = redact(old, roots)
    if new != old:
        path.write_text(new)


def write_bundle(result: dict, bundle: Path, export_file: Path | None, summary: str):
    validate(result)
    if export_file is not None:
        with open(export_file, "rb") as f, open(bundle / "export.ndjson.gz", "wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as g:
                shutil.copyfileobj(f, g, 1 << 20)
    (bundle / "summary.md").write_text(summary)
    (bundle / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")


def read_bundle(bundle: Path) -> dict:
    try:
        result = json.loads((bundle / "result.json").read_text())
    except (OSError, ValueError) as e:
        raise SetupError(f"{bundle} holds no readable result.json: {e}") from None
    if str(result.get("schema_version", "")).split(".")[0] != SCHEMA_VERSION.split(".")[0]:
        raise SetupError(f"The bundle has schema version {result.get('schema_version')}; this tool reads {SCHEMA_VERSION}.")
    validate(result)
    return result


def unpack_export(bundle: Path, result: dict, target: Path) -> Export:
    try:
        with gzip.open(bundle / "export.ndjson.gz", "rb") as f, open(target, "wb") as out:
            shutil.copyfileobj(f, out, 1 << 20)
    except (OSError, EOFError) as e:
        raise SetupError(f"The bundle's export cannot be unpacked: {e}") from None
    got = checkers.sha256_file(target)
    if got != result["export"]["sha256"]:
        raise SetupError(f"The export in the bundle has SHA-256 {got}, but its result is about {result['export']['sha256']}.")
    try:
        return Export.read(target)
    except ExportError as e:
        raise SetupError(f"The export in the bundle cannot be audited: {e}") from None


# ---- JSON Schema, the part of it that result.schema.json uses

_TYPES = {"object": dict, "array": list, "string": str, "null": type(None), "boolean": bool}


def _is(value, t) -> bool:
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[t])


def validate(value, schema=None, where="result"):
    s = SCHEMA if schema is None else schema
    if "$ref" in s:
        s = SCHEMA["$defs"][s["$ref"].rsplit("/", 1)[1]]
    types = s.get("type")
    if types and not any(_is(value, t) for t in ([types] if isinstance(types, str) else types)):
        raise ValueError(f"{where}: {type(value).__name__} is not {types}")
    if "enum" in s and value not in s["enum"]:
        raise ValueError(f"{where}: {value!r} is not one of {s['enum']}")
    if "pattern" in s and isinstance(value, str) and not re.search(s["pattern"], value):
        raise ValueError(f"{where}: {value!r} does not match {s['pattern']}")
    if isinstance(value, dict):
        for k in s.get("required", ()):
            if k not in value:
                raise ValueError(f"{where}: {k} is missing")
        props = s.get("properties", {})
        for k, v in value.items():
            if k in props:
                validate(v, props[k], f"{where}.{k}")
            elif s.get("additionalProperties") is False:
                raise ValueError(f"{where}: {k} is not in the schema")
    if isinstance(value, list) and "items" in s:
        for i, v in enumerate(value):
            validate(v, s["items"], f"{where}[{i}]")
