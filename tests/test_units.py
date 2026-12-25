import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lean_certify import action, certify
from lean_certify.export import Export, ExportError, axiom_class, parse_name, show
from lean_certify.project import public_url

from fakes import FakeProject, Records, world


def read(text, partial=False):
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "x.ndjson"
        p.write_text(text)
        return Export.read(p, partial)


class Reader(unittest.TestCase):
    def base(self):
        w = Records()
        world(w)
        return w

    def refused(self, text, why):
        with self.assertRaises(ExportError) as c:
            read(text)
        self.assertIn(why, str(c.exception))

    def test_two_readings_are_refused(self):
        w = self.base()
        self.refused(w.text().replace('"ie":1}', '"ie":7}', 1), "was due")
        self.refused(w.text() + json.dumps(w.lines[-1]) + "\n", "declared twice")
        self.refused(w.text() + '{"thm":{},"thm":{}}\n', "repeats a key")
        self.refused(w.text() + '{"in":%d,"str":{"pre":0,"str":"P"}}\n' % len(w.names), "two indices")
        self.refused(w.text() + "\n", "not a record")
        self.refused(w.text() + '{"news":{}}\n', "unknown declaration")
        self.refused(w.text() + json.dumps(w.lines[0]) + "\n", "second metadata")
        self.refused("", "no metadata")
        w.decl("thm", "late", w.const("Undeclared"), w.const("P"))
        self.refused(w.text(), "not declared before")

    def test_binder_names_and_metadata_do_not_matter_and_structure_does(self):
        def digest(binder="x", wrap=False, body=0):
            w = Records()
            w.decl("axiom", "P", w.prop())
            p = w.const("P")
            if wrap:
                p = w.expr(mdata={"expr": p, "data": {}})
            pi = w.expr(forallE={"name": w.name(binder), "type": p, "body": p if body == 0 else w.prop(), "binderInfo": "default"})
            w.decl("thm", "t", pi, w.const("P"))
            return read(w.text()).lookup("t").meaning
        self.assertEqual(digest(), digest("y", True))
        self.assertNotEqual(digest(), digest(body=1))

    def test_universe_names(self):
        w = self.base()
        w.lines.append({"param": w.name("u"), "il": 1})
        read(w.text())

    def test_names(self):
        for text in ("A.b", "A.«b c».3", "_private.M.0.x", "A.«».b"):
            self.assertEqual(show(parse_name(text)), text)
        for text in ("A..b", "«x", "a.", "«a»b"):
            with self.assertRaises(ValueError):
                parse_name(text)
        self.assertEqual(axiom_class("Lean.ofReduceBool"), "native")
        self.assertEqual(axiom_class("x._native.bv_decide.ax_1_3"), "native")
        self.assertEqual(axiom_class("Quot.sound"), "standard")
        self.assertEqual(axiom_class("My.propext"), "project")


class Privacy(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(public_url("https://user:secret@github.com/a/b.git"), "https://github.com/a/b")
        self.assertEqual(public_url("https://x.org/a?token=1"), "https://x.org/a")
        self.assertEqual(public_url("git@github.com:a/b.git"), "https://github.com/a/b")
        for hidden in ("/home/me/project", "file:///home/me/x", "../x", None):
            self.assertIsNone(public_url(hidden))

    def test_paths(self):
        text = certify.redact("/work/p/A.lean and /home/someone/x and " + str(Path.home()) + "/y", [Path("/work/p")])
        self.assertEqual(text, "<project>/A.lean and <home>/x and <home>/y")


class Action(FakeProject):
    def run_action(self, **inputs):
        self.outputs, self.summary = self.tmp / "outputs", self.tmp / "summary"
        for f in (self.outputs, self.summary):
            f.write_text("")
        env = {"IN_DIRECTORY": str(self.root), "IN_CHECKERS": "doppio", "IN_POLICY": "standard", "IN_MODE": "required",
               "RUNNER_TEMP": str(self.tmp), "GITHUB_OUTPUT": str(self.outputs), "GITHUB_STEP_SUMMARY": str(self.summary),
               "IN_THEOREMS": "", "IN_MODULES": "", "IN_TIMEOUT": "", "IN_MEMORY": "", **inputs}
        with mock.patch.dict(os.environ, env), mock.patch("lean_certify.checkers.install", side_effect=certify.SetupError("offline")):
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return action.main("install") or action.main("check")

    def test_modes(self):
        self.checker("doppio")
        self.assertEqual(self.run_action(), 0)
        self.assertIn("certified=true", self.outputs.read_text())
        self.checker("doppio", "print('verdict 2')", 2)
        self.assertEqual(self.run_action(), 1)
        self.assertEqual(self.run_action(IN_MODE="advisory"), 0)
        self.assertIn("certified=false", self.outputs.read_text())
        self.assertIn("NOT CERTIFIED", self.summary.read_text())

    def test_module_without_theorems_is_annotated(self):
        self.checker("doppio")
        with mock.patch("builtins.print") as said:
            self.assertEqual(self.run_action(IN_MODULES="A Gone"), 0)
        lines = [c.args[0] for c in said.call_args_list if c.args]
        self.assertIn("::warning title=lean-certify::Gone holds no theorem of its own, so nothing was certified for it", lines)

    def test_checker_that_cannot_be_installed(self):
        self.assertEqual(self.run_action(), 1)
        self.assertIn("NOT_RUN", self.summary.read_text())

    def test_bad_inputs(self):
        self.checker("doppio")
        for bad in ({"IN_MODE": "off"}, {"IN_CHECKERS": ""}, {"IN_CHECKERS": "x"}, {"IN_POLICY": "none"}):
            self.assertEqual(self.run_action(**bad), 2, bad)

    def test_allowed_axiom(self):
        self.checker("doppio")
        self.build(("A.oracular",))
        self.exports(theorems=("A.oracular",))
        self.assertEqual(self.run_action(), 1)
        self.assertEqual(self.run_action(IN_POLICY="standard, oracle"), 0)


if __name__ == "__main__":
    unittest.main()
