"""A small Lean project without Lean: a scripted `lake` and scripted checkers.

The exports are written here record by record, so a test can break exactly one thing.
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lean_certify import checkers, cli

META = {"meta": {"exporter": {"name": "leanexport", "version": "3.1.0"}, "lean": {"githash": "0" * 40, "version": "4.37.1"},
                 "format": {"version": "3.1.0"}}}


class Records:
    """Writes records with consecutive indices, sharing equal ones like the exporter does."""

    def __init__(self, first=META):
        self.lines = [copy.deepcopy(first)] if first else []
        self.names, self.levels, self.exprs = {(): 0}, {"zero": 0}, {}

    def _add(self, table, key, body, tag):
        if key not in table:
            table[key] = len(table)
            self.lines.append({**body, tag: table[key]})
        return table[key]

    def name(self, dotted):
        parts = tuple(int(p) if p.isdigit() else p for p in dotted.split(".")) if isinstance(dotted, str) else dotted
        if not parts:
            return 0
        pre = self.name(parts[:-1])
        body = {"num": {"pre": pre, "i": parts[-1]}} if isinstance(parts[-1], int) else {"str": {"pre": pre, "str": parts[-1]}}
        return self._add(self.names, parts, body, "in")

    def expr(self, **body):
        return self._add(self.exprs, json.dumps(body, sort_keys=True), body, "ie")

    def const(self, n):
        return self.expr(const={"name": self.name(n), "us": []})

    def app(self, f, a):
        return self.expr(app={"fn": f, "arg": a})

    def nat(self, n):
        return self.expr(natVal=str(n))

    def decl(self, tag, name, type, value=None, **extra):
        body = {"name": self.name(name), "levelParams": [], "type": type, **extra}
        if value is not None:
            body["value"] = value
        self.lines.append({tag: body})

    def prop(self):
        return self.expr(sort=0)

    def text(self):
        return "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in self.lines)


def world(w: Records, *, proofs=True, theorems=("A.good",), meaning="base", omit=(), good_as="thm"):
    """Declarations of the pretend project. `proofs=False` writes them the way the probe does."""
    def value(e):
        return e if proofs else None
    prop = w.prop()
    w.decl("def", "P", prop, w.nat(1))
    w.decl("def", "Q", prop, w.nat(2))
    w.decl("def", "Both", prop, w.const("P" if meaning == "base" else "Q"))
    used = {"A.good": ["propext"], "A.unfinished": ["sorryAx"], "A.compiled": ["A.compiled._native.native_decide.ax_1_1"],
            "A.oracular": ["oracle"], "A.indirect": ["A.unfinished"]}
    for t in theorems:
        if t == "A.indirect" and proofs and w.name("A.unfinished") not in [x["thm"]["name"] for x in w.lines if "thm" in x]:
            w.decl("axiom", "sorryAx", w.const("P"))
            w.decl("thm", "A.unfinished", w.const("Both"), w.const("sorryAx"))
        if proofs and t != "A.indirect":
            for a in used[t]:
                w.decl("axiom", a, w.const("P"))
        if t in omit:
            continue
        w.decl(good_as if t == "A.good" else "thm", t, w.const("Both"), value(w.const(used[t][0])))


LAKE = '''#!{python}
import json, os, shutil, sys
here = {here!r}
a = sys.argv[1:]
if a[:1] == ["build"]:
    sys.exit(os.path.exists(here + "/stale") and 3)
if a[:3] == ["env", "lean", "--version"]:
    print("Lean (version 4.37.1, x86_64-unknown-linux-gnu, commit 0000, Release)")
elif a[:3] == ["env", "lean", "--print-prefix"]:
    print(here + "/toolchain")
elif a[:3] == ["env", "lean", "--run"]:
    req = json.load(open(a[4]))
    shutil.copy(here + "/" + req["mode"] + ".ndjson", a[5])
elif a[1].endswith("leanexport"):
    open(here + "/export-args.json", "w").write(json.dumps(a[2:]))
    sys.stdout.write(open(here + "/export.ndjson").read())
    sys.stderr.write(open(here + "/export.stderr").read())
    sys.exit(int(open(here + "/export.status").read()))
else:
    sys.exit("fake lake: " + repr(a))
'''

ACCEPT = {
    "doppio": "print('verdict 0')",
    "con-leche": "import json; n = sum('ie' not in r and 'in' not in r and 'il' not in r and 'meta' not in r for r in map(json.loads, open('export.ndjson')))\n"
                 "print(f'con-leche: accepted {n} declarations (--verified)')",
    "leap": "import sys; sys.stdin.read(); print('checked 3 declaration groups (1 threads configured)', file=sys.stderr)",
    "nanoda": "assert os.path.exists('nanoda.json'); print('Checked 99 declarations with no errors')",
}


class FakeProject(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.here = self.tmp / "fake"
        (self.here / "toolchain/bin").mkdir(parents=True)
        (self.here / "toolchain/bin/leanexport").touch()
        (self.tmp / "bin").mkdir()
        lake = self.tmp / "bin" / "lake"
        lake.write_text(LAKE.format(python=sys.executable, here=str(self.here)))
        lake.chmod(0o755)
        self.root = self.tmp / "project"
        (self.root / ".lake/build/lib/lean").mkdir(parents=True)
        (self.root / ".lake/build/lib/lean/A.olean").touch()
        (self.root / "lakefile.toml").write_text('name = "a"\n')
        (self.root / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n")
        pins = copy.deepcopy(checkers.PINS)
        self.pins = pins
        for p in (mock.patch.dict(os.environ, {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "LEAN_CERTIFY_HOME": str(self.tmp / "cache")}),
                  mock.patch.object(checkers, "PINS", pins)):
            p.start()
            self.addCleanup(p.stop)
        self.build()
        self.exports()

    # ---- the pretend build and export

    def build(self, theorems=("A.good",), problems=(), modules=None, declared_axioms=()):
        w = Records(None)
        world(w, proofs=False, theorems=theorems)
        rows = [{"name": t, "id": w.name(t), "exportable": True, "module": "A", "statement": "Both", "generated": False} for t in theorems]
        w.lines.append({"probe": {"theorems": rows, "problems": list(problems), "auxiliary_theorems": 0,
                                  "declared_axioms": list(declared_axioms), "lean": "4.37.1"}})
        (self.here / "describe.ndjson").write_text(w.text())
        modules = modules or [{"module": "A", "built": True, "hidden": False, "theorems": len(theorems), "declares": list(theorems)}]
        (self.here / "locate.ndjson").write_text(json.dumps({"probe": {"modules": modules, "lean": "4.37.1"}}) + "\n")

    def exports(self, text=None, stderr="", status=0, **kw):
        if text is None:
            w = Records()
            world(w, **kw)
            text = w.text()
        (self.here / "export.ndjson").write_text(text)
        (self.here / "export.stderr").write_text(stderr)
        (self.here / "export.status").write_text(str(status))
        return text

    def checker(self, name, body=None, status=0):
        """Install a scripted checker."""
        home = checkers.checker_home(name)
        home.mkdir(parents=True, exist_ok=True)
        (home / "bin").write_text(f"#!{sys.executable}\nimport os, sys, time\n{ACCEPT[name] if body is None else body}\nsys.stdout.flush()\nsys.exit({status})\n")
        (home / "bin").chmod(0o755)
        sha = checkers.sha256_file(home / "bin")
        if "sha256" in self.pins["checkers"][name]:
            self.pins["checkers"][name]["sha256"] = sha
        (home / "receipt.json").write_text(json.dumps({"source": "x", "commit": self.pins["checkers"][name]["commit"], "sha256": sha}))

    # ---- running

    def tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = cli.main([str(a) for a in args])
        return status, out.getvalue()

    def check(self, *args):
        self.bundle = self.tmp / "bundle"
        status, self.text = self.tool("check", "--project", self.root, "--out", self.bundle, *args)
        f = self.bundle / "result.json"
        self.result = json.loads(f.read_text()) if f.exists() else None
        return status

    def verdicts(self):
        return {r["name"]: r["verdict"] for r in self.result["checkers"]}
