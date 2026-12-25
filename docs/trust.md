# What a result means

**CERTIFIED** says all of this about every theorem in `result.json`:

1. Lake reported that the build is up to date with the source at the recorded commit. If `source.dirty` is true, there were uncommitted changes too.
2. The export, named by its SHA-256, holds the theorem *as a theorem*, not as an axiom and not under a different kind.
3. Its statement in the export is the one in the build, and so is every definition that the statement rests on.
4. The theorem depends on `propext`, `Classical.choice` and `Quot.sound` at most, or also on the axioms in `also_allowed`. In that case `conditional_on` names them and the theorem holds only if they do.
5. Every requested checker read that same file and accepted it.

If one of these fails, or no theorem was selected, the result is NOT CERTIFIED, and `reasons` says why.

## Why the export is compared with the build

A checker says that what is in the file is right. It cannot say that your theorem is in the file. The exporter prints an error and still exits with 0 when it does not find a name, and Doppio then accepts a file without theorems. The tests repeat this with the real programs.

So a small Lean program, [Probe.lean](../src/lean_certify/Probe.lean), reads the compiled modules and writes down each statement with the definitions below it. The export is compared with that, ignoring names of bound variables and metadata. Proofs are not compared; the checkers check them. An export given with `--export` outside its project has no build to be compared with, so it is never certified.

## Axioms

They are collected from the export, through every definition and proof. A checker's verdict does not replace this: leap accepts any axiom, nanoda only the three standard ones, and Doppio and con-leche accept `Lean.trustCompiler`, `Lean.ofReduceBool` and `Lean.ofReduceNat`. Classes: `standard`, `sorry`, `native` (the result of compiled code, from `native_decide` or `bv_decide`) and `project`.

## What you still trust

| Part | Why |
|---|---|
| At least one accepting checker | A theorem is wrongly certified only if every requested checker is wrong about it. Doppio and con-leche share a design, so one error can affect both. Compare `checker_lineages`. |
| Doppio's proof | It covers the exact binary whose SHA-256 is pinned here, relative to con-leche. Its README lists its assumptions. |
| The builds of con-leche, leap and nanoda | They are built from a fixed commit on your computer or runner. The receipt records the SHA-256 of what was built. That is not a comparison with a published binary. |
| The probe and the auditor in this repository | They decide which theorem was checked and on which axioms. They are tested, not proved. The probe runs in Lean and trusts the `.olean` files. It also runs the project's own initializers to load notation, so a hostile project could tamper with it. Certify code that you would be willing to build. |
| Lean's elaborator | It turned your source into the statement. Read the statement in `result.json`; pretty-printing can hide details, and very long ones are shortened. |
| Hardware, Linux and the GitHub runner and its cache | They ran all of it. |

## What is not assessed

`levels` in `result.json` keeps these apart: built by Lean, exported, accepted by the checkers, axiom policy met. Two more are always "not assessed": whether the definitions correspond to an implementation, and whether an application is safe end to end.

`lean-certify reproduce` checks the export in a bundle again. It compares statements with the digests in the bundle, so it does not show that the export belongs to the source. For that, build the source and run `check`.
