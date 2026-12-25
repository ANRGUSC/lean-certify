"""The honesty rules, end to end through the command line."""

import json
import re
import unittest

from lean_certify import certify

from fakes import FakeProject, Records, world


class Honesty(FakeProject):
    def test_certified(self):
        for c in ("doppio", "con-leche", "leap", "nanoda"):
            self.checker(c)
        self.assertEqual(self.check("--all"), 0, self.text)
        self.assertEqual(set(self.verdicts().values()), {"ACCEPTED"})
        o = self.result["outcome"]
        self.assertEqual((o["certified"], o["reasons"], o["conditional_on"]), (True, [], []))
        self.assertEqual(json.loads((self.here / "export-args.json").read_text()), ["A", "--", "A.good"])

    # Rule 1: an accepted export says nothing about a theorem that is not in it.

    def test_exporter_exits_0_without_the_theorem(self):
        self.checker("doppio")
        self.exports(omit=("A.good",))
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})
        self.assertIn("A.good is missing from the export", self.text)

    def test_exporter_panics_and_exits_0(self):
        self.checker("doppio")
        self.exports(stderr="PANIC at LeanExport: Constant A.good not found in environment.\n")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})
        self.assertIn("PANIC", (self.bundle / "exporter.stderr.txt").read_text())

    def test_exporter_fails(self):
        self.checker("doppio")
        self.exports(status=1, stderr="object file does not exist")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})

    def test_cut_off_export(self):
        self.checker("doppio")
        self.exports(self.exports()[:-10])
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})

    def test_theorem_exported_as_an_axiom(self):
        self.checker("doppio")
        self.exports(good_as="axiom")
        self.assertEqual(self.check(), 1)
        self.assertIn("as an axiom", self.text)

    def test_definition_under_the_statement_differs(self):
        self.checker("doppio")
        self.exports(meaning="other")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.result["theorems"][0]["statement_match"], "MISMATCH")
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})

    def test_name_that_the_build_does_not_have(self):
        self.checker("doppio")
        self.build(problems=[{"name": "A.nope", "problem": "is not declared in the built modules"}])
        self.assertEqual(self.check("A.good", "A.nope"), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})

    def test_export_without_a_build_is_never_certified(self):
        self.checker("doppio")
        bundle = self.tmp / "bundle"
        status, text = self.tool("check", "--project", self.tmp, "--export", self.here / "export.ndjson", "A.good", "--out", bundle)
        r = json.loads((bundle / "result.json").read_text())
        self.assertEqual((status, r["checkers"][0]["verdict"], r["theorems"][0]["statement_match"]), (1, "ACCEPTED", "NOT_COMPARED"))

    # Rule 2: axioms are reported apart from the verdict, and by name.

    def test_axioms(self):
        cases = {"A.unfinished": ("sorryAx", "sorry"), "A.indirect": ("sorryAx", "sorry"),
                 "A.compiled": ("A.compiled._native.native_decide.ax_1_1", "native"), "A.oracular": ("oracle", "project")}
        self.checker("leap")
        for theorem, (axiom, cls) in cases.items():
            self.build((theorem,))
            self.exports(theorems=(theorem,))
            self.assertEqual(self.check("--checker", "leap"), 1, theorem)
            self.assertEqual(self.verdicts(), {"leap": "ACCEPTED"})
            self.assertEqual([(a["name"], a["class"], a["allowed"]) for a in self.result["theorems"][0]["axioms"]], [(axiom, cls, False)])
            self.assertIn(axiom, self.text)
            self.assertEqual(self.tool("audit", "--project", self.root)[0], 1)

    def test_allowed_axiom_makes_the_result_conditional(self):
        self.checker("leap")
        self.build(("A.oracular",))
        self.exports(theorems=("A.oracular",))
        self.assertEqual(self.check("--checker", "leap", "--allow-axiom", "oracle"), 0)
        self.assertEqual(self.result["outcome"]["conditional_on"], ["oracle"])
        self.assertIn("conditional on oracle", self.text)

    def test_sorry_cannot_be_allowed(self):
        self.assertEqual(self.check("--allow-axiom", "sorryAx"), 2)

    def test_unused_axiom_is_listed(self):
        self.checker("doppio")
        self.build(declared_axioms=["A.unused"])
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.result["declared_axioms"], [{"name": "A.unused", "class": "project"}])

    # Rule 3: everything except ACCEPTED fails.

    def test_statuses(self):
        table = {"doppio": {1: "REJECTED", 2: "DECLINED", 3: "RESOURCE_LIMIT", 125: "CHECKER_ERROR", 77: "CHECKER_ERROR"},
                 "con-leche": {1: "REJECTED", 2: "DECLINED", 3: "CHECKER_ERROR", 134: "CHECKER_ERROR"},
                 "leap": {1: "REJECTED", 2: "DECLINED", 3: "CHECKER_ERROR", 101: "CHECKER_ERROR"},
                 "nanoda": {1: "DECLINED", 101: "REJECTED", 2: "CHECKER_ERROR"}}
        for name, statuses in table.items():
            for status, verdict in statuses.items():
                self.checker(name, "print('something')", status)
                self.assertEqual(self.check("--checker", name), 1)
                self.assertEqual(self.verdicts(), {name: verdict})
                self.assertEqual(self.result["checkers"][0]["exit_status"], status)
                self.assertEqual((self.bundle / f"{name}.stdout.txt").read_text(), "something\n")

    def test_status_0_without_the_acceptance_line(self):
        for name in ("doppio", "con-leche", "leap", "nanoda"):
            self.checker(name, "pass")
            self.assertEqual(self.check("--checker", name), 1)
            self.assertEqual(self.verdicts(), {name: "CHECKER_ERROR"})

    def test_con_leche_accepts_fewer_declarations(self):
        self.checker("con-leche", "print('con-leche: accepted 1 declarations (--verified)')")
        self.assertEqual(self.check("--checker", "con-leche"), 1)
        self.assertEqual(self.verdicts(), {"con-leche": "CHECKER_ERROR"})

    def test_crash(self):
        self.checker("doppio", "os.kill(os.getpid(), 11)")
        self.assertEqual(self.check(), 1)
        self.assertEqual((self.verdicts(), self.result["checkers"][0]["signal"]), ({"doppio": "CHECKER_ERROR"}, "SIGSEGV"))

    def test_timeout(self):
        self.checker("doppio", "time.sleep(60)")
        self.assertEqual(self.check("--timeout", "0.2"), 1)
        self.assertEqual(self.verdicts(), {"doppio": "TIMEOUT"})
        self.assertLess(self.result["checkers"][0]["wall_seconds"], 10)

    def test_memory_limit(self):
        self.checker("doppio", "x = bytearray(300 << 20); time.sleep(60)")
        self.assertEqual(self.check("--memory-gib", "0.1"), 1)
        self.assertEqual(self.verdicts(), {"doppio": "RESOURCE_LIMIT"})
        self.assertLess(self.result["checkers"][0]["wall_seconds"], 30)

    def test_no_theorem_selected(self):
        self.checker("doppio")
        self.build((), modules=[{"module": "A", "built": True, "hidden": False, "theorems": 0, "declares": []}])
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "EXPORT_FAILED"})
        self.assertIn("No theorem was selected", self.text)

    def test_module_without_theorems_is_pointed_out(self):
        self.checker("doppio")
        self.assertEqual(self.check("--module", "A", "--module", "Gone", "--module", "Gone"), 0)
        self.assertEqual(self.result["warnings"], ["Gone holds no theorem of its own, so nothing was certified for it"])
        self.assertIn("Warning: Gone holds no theorem", self.text)
        self.assertIn("- Warning: Gone holds no theorem", (self.bundle / "summary.md").read_text())
        self.assertEqual(self.tool("reproduce", self.bundle)[0], 0)
        for args in (("--module", "A"), (), ("--module", "A", "--module", "Gone", "A.good")):
            self.assertEqual(self.check(*args), 0)
            self.assertEqual(self.result["warnings"], [], args)

    def test_format_that_the_checker_does_not_read(self):
        self.checker("leap")
        self.exports(self.exports().replace("3.1.0", "3.2.0"))
        self.assertEqual(self.check("--checker", "leap"), 1)
        self.assertEqual(self.verdicts(), {"leap": "UNSUPPORTED"})

    def test_lean_version_that_the_checker_does_not_support(self):
        self.checker("leap")
        self.checker("nanoda")
        for lean, nanoda in (("4.22.0", "UNSUPPORTED"), ("4.26.0", "ACCEPTED")):
            self.exports(re.sub(r'("version": ?)"4\.37\.1"', rf'\1"{lean}"', self.exports()))
            self.assertEqual(self.check("--checker", "leap", "--checker", "nanoda"), 1)
            self.assertEqual(self.verdicts(), {"leap": "UNSUPPORTED", "nanoda": nanoda})

    def test_nanoda_accepts_fewer_declarations(self):
        self.checker("nanoda", "print('Checked 1 declarations with no errors')")
        self.assertEqual(self.check("--checker", "nanoda"), 1)
        self.assertEqual(self.verdicts(), {"nanoda": "CHECKER_ERROR"})

    def test_advisory_mode_exits_0_with_the_true_verdict(self):
        self.checker("doppio", "print('verdict 1')", 1)
        self.assertEqual(self.check("--advisory"), 0)
        self.assertFalse(self.result["outcome"]["certified"])
        self.assertIn("NOT CERTIFIED", (self.bundle / "summary.md").read_text())

    def test_stale_or_missing_build(self):
        self.checker("doppio")
        (self.here / "stale").touch()
        self.assertEqual(self.check(), 2)
        self.assertIn("lake build", self.text)
        (self.root / ".lake/build/lib/lean/A.olean").unlink()
        self.assertEqual(self.check(), 2)

    # Rule 4: no checker stands in for another.

    def test_missing_checker(self):
        self.checker("doppio")
        self.assertEqual(self.check("--checker", "doppio", "--checker", "con-leche"), 1)
        self.assertEqual(self.verdicts(), {"doppio": "ACCEPTED", "con-leche": "NOT_RUN"})
        self.assertIn("lean-certify doctor --install con-leche", self.text)
        self.assertEqual(self.check("--checker", "dopio"), 2)

    def test_replaced_executable(self):
        self.checker("doppio")
        from lean_certify import checkers
        with open(checkers.checker_home("doppio") / "bin", "a") as f:
            f.write("# changed\n")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "NOT_RUN"})

    # Rule 5: a disagreement needs one acceptance and one rejection.

    def test_disagreement(self):
        self.checker("doppio")
        for status, expected in ((1, True), (2, False), (3, False)):
            self.checker("leap", "pass", status)
            self.assertEqual(self.check("--checker", "doppio", "--checker", "leap"), 1)
            self.assertEqual(self.result["outcome"]["disagreement"], expected)
            self.assertEqual("DISAGREEMENT" in self.text, expected)

    def test_export_changed_during_the_check(self):
        self.checker("doppio", "open('export.ndjson', 'a').write('x'); print('verdict 0')")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.verdicts(), {"doppio": "CHECKER_ERROR"})


class Bundle(FakeProject):
    def test_contents(self):
        self.checker("doppio", "print(os.getcwd() * 0 + 'verdict 0'); print(sorted(os.environ), file=sys.stderr)")
        self.assertEqual(self.check(), 0)
        self.assertEqual(sorted(p.name for p in self.bundle.iterdir()),
                         ["doppio.stderr.txt", "doppio.stdout.txt", "export.ndjson.gz", "result.json", "summary.md"])
        for p in self.bundle.iterdir():
            if p.suffix != ".gz":
                self.assertNotIn(str(self.tmp), p.read_text(), p)
        self.assertNotIn("HOME", (self.bundle / "doppio.stderr.txt").read_text())
        self.assertEqual(self.tool("report", self.bundle)[0], 0)

    def test_reproduce(self):
        self.checker("doppio")
        self.checker("leap")
        self.assertEqual(self.check("--checker", "doppio", "--checker", "leap"), 0)
        (self.tmp / "bin" / "lake").unlink()  # it needs no project and no Lean
        self.assertEqual(self.tool("reproduce", self.bundle)[0], 0)
        self.checker("leap", "pass", 1)
        status, text = self.tool("reproduce", self.bundle)
        self.assertEqual(status, 1)
        self.assertIn("the bundle records ACCEPTED, this run gave REJECTED", text)
        self.assertIn("NOT reproduced", text)

    def test_reproduce_needs_the_checker(self):
        self.assertEqual(self.check(), 1)  # NOT_RUN here
        status, text = self.tool("reproduce", self.bundle)
        self.assertEqual(status, 1)
        self.assertIn("NOT reproduced", text)

    def test_reproduce_notices_another_export(self):
        import gzip
        self.checker("doppio")
        self.check()
        with gzip.open(self.bundle / "export.ndjson.gz", "wt") as f:
            f.write(self.exports(theorems=("A.good", "A.oracular")))
        self.assertEqual(self.tool("reproduce", self.bundle)[0], 2)

    def test_never_deletes_something_else(self):
        self.checker("doppio")
        keep = self.tmp / "bundle" / "thesis.tex"
        keep.parent.mkdir()
        keep.write_text("x")
        self.assertEqual(self.check(), 2)
        self.assertTrue(keep.exists())

    def test_schema(self):
        self.checker("doppio")
        self.check()
        certify.validate(self.result)
        for broken in ({**self.result, "extra": 1}, {k: v for k, v in self.result.items() if k != "outcome"},
                       {**self.result, "checkers": [{**self.result["checkers"][0], "verdict": "FINE"}]}):
            with self.assertRaises(ValueError):
                certify.validate(broken)
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema is not installed")
        jsonschema.Draft202012Validator.check_schema(certify.SCHEMA)
        jsonschema.validate(self.result, certify.SCHEMA)


class Export(FakeProject):
    def test_command_writes_only_complete_exports(self):
        out = self.tmp / "out.ndjson"
        self.assertEqual(self.tool("export", "--project", self.root, "-o", out)[0], 0)
        self.assertEqual(out.read_text(), (self.here / "export.ndjson").read_text())
        out.unlink()
        self.exports(omit=("A.good",))
        self.assertEqual(self.tool("export", "--project", self.root, "-o", out)[0], 1)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
