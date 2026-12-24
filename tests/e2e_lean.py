"""End-to-end tests with a real Lean toolchain and the real checkers. CI runs them.

    DEMO_TOOLCHAIN=leanprover/lean4:v4.37.1 PYTHONPATH=src python3 -m unittest -v tests/e2e_lean.py
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from lean_certify import checkers, cli
from lean_certify.export import Export

DEMO = Path(__file__).parent.parent / "examples" / "demo"
GOOD = ["--module", "Demo.Basic", "--module", "Demo.Tree"]


def tool(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main([str(a) for a in args])
    text = out.getvalue() + err.getvalue()
    print(f"\n$ lean-certify {' '.join(map(str, args))}\n{text}[exit {status}]")
    return status, text


class Demo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.root = cls.tmp / "demo"
        shutil.copytree(DEMO, cls.root, ignore=shutil.ignore_patterns(".lake"))
        cls.toolchain = os.environ["DEMO_TOOLCHAIN"]
        (cls.root / "lean-toolchain").write_text(cls.toolchain + "\n")
        cls.minor = int(cls.toolchain.split(":v4.")[1].split(".")[0])
        if cls.minor >= 38:  # there `native_decide` has to be allowed explicitly
            f = cls.root / "Unsound.lean"
            f.write_text(f.read_text().replace("theorem by_compiler", "set_option trustEvalAsAxioms true in\ntheorem by_compiler"))
        subprocess.run(["lake", "build"], cwd=cls.root, check=True)
        tool("doctor", "--project", cls.root, "--install", "exporter")
        cls.bundles = Path(os.environ.get("BUNDLES") or cls.tmp / "bundles")
        cls.bundles.mkdir(parents=True, exist_ok=True)

    def check(self, name, *args):
        bundle = self.bundles / name
        args = (*(() if "--timeout" in args else ("--timeout", "120")), *args)
        status, text = tool("check", "--project", self.root, "--out", bundle, *args)
        result = json.loads((bundle / "result.json").read_text()) if (bundle / "result.json").exists() else None
        return status, text, result

    def verdicts(self, result):
        return {r["name"]: r["verdict"] for r in result["checkers"]}

    def make_export(self, *names):
        path = self.tmp / "made.ndjson"
        self.assertEqual(tool("export", "--project", self.root, "-o", path, *names)[0], 0)
        return path

    def raw_exporter(self, *args):
        from lean_certify.project import Project
        path, _ = Project(self.root).exporter()
        return subprocess.run(["lake", "env", str(path), *args], cwd=self.root, capture_output=True)

    def doppio(self, path):
        return subprocess.run([checkers.checker_home("doppio") / "bin", path], capture_output=True).returncode

    # ---- what must pass

    def test_sound_modules_are_certified(self):
        status, _, r = self.check("good", *GOOD, "--checker", "doppio", "--checker", "con-leche")
        self.assertEqual(self.verdicts(r), {"doppio": "ACCEPTED", "con-leche": "ACCEPTED"})
        self.assertEqual(status, 0)
        self.assertTrue(r["outcome"]["certified"])
        names = {t["name"] for t in r["theorems"]}
        self.assertLessEqual({"Demo.two", "Demo.Range.lo_add_width", "Demo.Tree.mirror_mirror", "Demo.greeting"}, names)
        self.assertTrue(any(n.startswith("_private.") for n in names), names)
        by = {t["name"]: t for t in r["theorems"]}
        self.assertEqual(by["Demo.two"]["statement"], "1 + 1 = 2")
        self.assertEqual((by["Demo.Tree.node.injEq"]["generated"], by["Demo.Tree.mirror_mirror"]["generated"]), (True, False))
        self.assertTrue(all(t["statement_match"] == "MATCH" and t["statement"] for t in r["theorems"]))
        self.assertEqual(r["export"]["exporter"]["name"], "lean4export" if self.minor < 35 else "leanexport")
        # No path of this machine ends up in the evidence.
        for f in (self.bundles / "good").glob("*.*"):
            if f.suffix != ".gz":
                self.assertNotIn(str(Path.home()), f.read_text(), f)
                self.assertNotIn(str(self.tmp), f.read_text(), f)
        # Someone else can repeat it without the project.
        self.assertEqual(tool("reproduce", self.bundles / "good")[0], 0)

    def test_checker_of_another_lineage(self):
        if self.minor < 35:
            # leap documents support from Lean 4.35 on. With this toolchain it finds no end on a string computation
            # that the other checkers accept, and the tool has to say TIMEOUT. The other theorems are accepted.
            status, _, r = self.check("leap-string", "Demo.greeting", "--checker", "leap", "--timeout", "30")
            self.assertEqual((status, self.verdicts(r)), (1, {"leap": "TIMEOUT"}))
            status, _, r = self.check("leap", "Demo.two", "Demo.add_swap", "Demo.mask", "Demo.Range.lo_add_width",
                                      "Demo.Tree.mirror_mirror", "--checker", "leap")
        else:
            status, _, r = self.check("leap", *GOOD, "--checker", "leap")
        if self.minor >= 38:  # format 3.2, which the pinned leap does not read
            self.assertEqual((status, self.verdicts(r)), (1, {"leap": "UNSUPPORTED"}))
        else:
            self.assertEqual((status, self.verdicts(r)), (0, {"leap": "ACCEPTED"}))
            self.assertEqual(r["outcome"]["checker_lineages"], ["leap"])

    def test_one_theorem_by_name(self):
        status, _, r = self.check("one", "Demo.Tree.mirror_mirror")
        self.assertEqual((status, [t["name"] for t in r["theorems"]]), (0, ["Demo.Tree.mirror_mirror"]))
        self.assertEqual(r["export"]["modules"], ["Demo.Tree"])

    def test_module_system(self):
        status, _, r = self.check("sealed", "--module", "Demo.Sealed")
        names = [t["name"] for t in r["theorems"]]
        self.assertEqual(status, 0)
        self.assertIn("Demo.self_add_even", names)
        self.assertTrue(any(n.startswith("_private.") and n.endswith("twice_even") for n in names), names)
        status, _, r = self.check("sealed-one", "Demo.self_add_even")
        self.assertEqual((status, r["export"]["modules"]), (0, ["Demo.Sealed"]))

    # ---- what must fail

    def test_whole_project_with_unsound_parts(self):
        status, _, r = self.check("project", "--all")
        self.assertEqual(status, 1)
        v = self.verdicts(r)
        self.assertEqual((v["doppio"], v["con-leche"]), ("DECLINED", "DECLINED"))
        by = {t["name"]: {a["name"]: a["class"] for a in t["axioms"]} for t in r["theorems"]}
        self.assertEqual(by["Unsound.unfinished"], {"sorryAx": "sorry"})
        self.assertEqual(by["Unsound.relies_on_unfinished"], {"sorryAx": "sorry"})
        self.assertEqual(by["Unsound.from_oracle"], {"Unsound.oracle": "project"})
        self.assertIn("native", by["Unsound.by_compiler"].values())
        self.assertTrue(next(t for t in r["theorems"] if t["name"] == "Demo.two")["policy_compliant"])
        self.assertIn("Unsound.oracle", [a["name"] for a in r["declared_axioms"]])

    def test_axiom_policy_fails_even_when_a_checker_accepts(self):
        status, _, r = self.check("oracle", "Unsound.from_oracle", "--checker", "leap")
        self.assertEqual(status, 1)
        self.assertFalse(r["theorems"][0]["policy_compliant"])
        status, _, r = self.check("oracle-allowed", "Unsound.from_oracle", "--checker", "leap", "--allow-axiom", "Unsound.oracle")
        if self.verdicts(r) == {"leap": "ACCEPTED"}:
            self.assertEqual((status, r["outcome"]["conditional_on"]), (0, ["Unsound.oracle"]))
        else:
            self.assertEqual(status, 1)

    def test_advisory_mode_states_the_same_verdict(self):
        status, text, r = self.check("advisory", "Unsound.unfinished", "--advisory")
        self.assertEqual(status, 0)
        self.assertFalse(r["outcome"]["certified"])
        self.assertIn("NOT CERTIFIED", text)

    def test_names_that_are_not_theorems(self):
        for name in ("Demo.no_such_theorem", "Unsound.notATheorem", "Unsound.oracle"):
            status, _, r = self.check("missing", "Demo.two", name)
            self.assertEqual((status, self.verdicts(r)), (1, {"doppio": "EXPORT_FAILED"}), name)

    def test_exporter_that_exits_0_and_doppio_that_accepts_nothing(self):
        """The real failure: exporter status 0, Doppio status 0, and no theorem anywhere."""
        run = self.raw_exporter("Demo.Basic", "--", "Demo.no_such_theorem")
        print("exporter status", run.returncode, "bytes", len(run.stdout), run.stderr.decode()[:300])
        self.assertEqual(run.returncode, 0)
        path = self.tmp / "nearly-empty.ndjson"
        path.write_bytes(run.stdout)
        self.assertEqual(self.doppio(path), 0)
        status, _, r = self.check("nearly-empty", "Demo.two", "--export", path)
        self.assertEqual((status, self.verdicts(r)), (1, {"doppio": "EXPORT_FAILED"}))
        run = self.raw_exporter("Demo.NoSuchModule", "--", "Demo.two")
        print("missing module: exporter status", run.returncode, "bytes", len(run.stdout), run.stderr.decode()[:300])
        status, text, r = self.check("no-module", "--module", "Demo.NoSuchModule")
        self.assertEqual(status, 2)
        self.assertIn("Demo.NoSuchModule", text)

    def edit(self, path, change):
        lines = [json.loads(x) for x in path.read_text().splitlines()]
        change(lines, Export.read(path))
        out = self.tmp / "edited.ndjson"
        out.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines))
        return out

    def test_tampered_proof_is_rejected(self):
        path = self.make_export("Demo.two", "Demo.add_swap")

        def change(lines, export):
            thms = {export.names[x["thm"]["name"]]: x["thm"] for x in lines if "thm" in x}
            thms["Demo", "add_swap"]["value"] = thms["Demo", "two"]["value"]

        edited = self.edit(path, change)
        for c in ("doppio", "con-leche") + (("leap",) if self.minor < 38 else ()):
            status, _, r = self.check("bad-proof", "Demo.add_swap", "--export", edited, "--checker", c)
            self.assertEqual((status, r["theorems"][0]["statement_match"], self.verdicts(r)), (1, "MATCH", {c: "REJECTED"}))

    def test_tampered_statement_or_definition_is_noticed(self):
        path = self.make_export("Demo.two", "Demo.Range.lo_add_width")

        def statement(lines, export):
            thms = {export.names[x["thm"]["name"]]: x["thm"] for x in lines if "thm" in x}
            wide, two = thms["Demo", "Range", "lo_add_width"], thms["Demo", "two"]
            wide["type"], wide["value"] = two["type"], two["value"]

        def definition(lines, export):
            defs = {export.names[x["def"]["name"]]: x["def"] for x in lines if "def" in x}
            # `Range.width` becomes `Range.lo`: the statement text stays the same.
            defs["Demo", "Range", "width"]["value"] = defs["Demo", "Range", "lo"]["value"]

        for change in (statement, definition):
            status, _, r = self.check("bad-statement", "Demo.Range.lo_add_width", "--export", self.edit(path, change))
            self.assertEqual((status, r["theorems"][0]["statement_match"], self.verdicts(r)),
                             (1, "MISMATCH", {"doppio": "EXPORT_FAILED"}))

    def test_limits(self):
        status, _, r = self.check("time", "Demo.Range.lo_add_width", "--checker", "con-leche", "--timeout", "0.005")
        self.assertEqual((status, self.verdicts(r)), (1, {"con-leche": "TIMEOUT"}))
        status, _, r = self.check("memory", "Demo.Range.lo_add_width", "--memory-gib", "0.005")
        self.assertEqual((status, self.verdicts(r)), (1, {"doppio": "RESOURCE_LIMIT"}))

    def test_source_changed_after_the_build(self):
        f = self.root / "Demo" / "Basic.lean"
        old = f.read_text()
        try:
            f.write_text(old.replace("1 + 1 = 2", "2 + 2 = 4"))
            status, text, _ = self.check("stale", "Demo.two")
            self.assertEqual(status, 2)
            self.assertIn("lake build", text)
        finally:
            f.write_text(old)


if __name__ == "__main__":
    unittest.main()
