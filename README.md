# lean-certify

`lake build` checks proofs with Lean's own kernel. `lean-certify` then takes the theorems out of the build and has separate proof checkers check them again. It also confirms that what they checked is what you built, and lists the axioms behind every theorem.

## Use it

You need Python 3.11 and a Lean 4 project on x86-64 Linux.

```sh
pip install git+https://github.com/ANRGUSC/lean-certify
lean-certify doctor --install doppio     # once

lake build
lean-certify check
```

```
doppio     ACCEPTED  0.21 s
CERTIFIED: 14 theorems
Evidence: .lake/lean-certify
```

The command exits with 0 only if every selected theorem is certified, 1 if not, and 2 if it could not do what you asked.

| To | Run |
|---|---|
| check some theorems | `lean-certify check My.theorem My.other` (or `@names.txt`) |
| check modules | `lean-certify check --module My.Basic --module My.Main` |
| use more checkers | `lean-certify check --checker doppio --checker leap`, or `--all` |
| see the axioms only | `lean-certify audit` |
| accept a further axiom | `lean-certify check --allow-axiom My.axiom`; the result then says "conditional on My.axiom" |
| keep a job green while you look | `lean-certify check --advisory`; the verdict stays the same |
| repeat someone's result | `lean-certify reproduce BUNDLE`; this needs the checkers and no Lean project |
| write only the export | `lean-certify export -o proofs.ndjson` |

`lean-certify COMMAND --help` lists the few remaining options.

## In GitHub Actions

Add this after the step that runs `lake build`. Replace `COMMIT` with a full commit of this repository.

```yaml
      - uses: ANRGUSC/lean-certify@COMMIT
        with:
          checkers: doppio,con-leche     # default: doppio
          modules: My.Basic, My.Main     # default: the whole project
          mode: advisory                 # default: required, which fails the job unless all is certified
```

It writes a job summary and uploads the evidence. [action.yml](action.yml) describes every input. Building con-leche or leap takes some minutes; the action caches them. [ci.yml](.github/workflows/ci.yml) shows a complete job.

## Checkers

| Name | What it is | Lineage | Install needs |
|---|---|---|---|
| `doppio` | [Doppio](https://github.com/leanprover/doppio), x86-64 assembly. An experimental research preview | con-leche | nothing |
| `con-leche` | [con-leche](https://github.com/leanprover/con-leche), written in Lean and proved consistent | con-leche | elan |
| `leap` | [leap-kernel](https://github.com/zksecurity/leap), written in Rust | leap | Rust 1.88 |

Doppio and con-leche share one design, so for a second opinion add `leap`. Each checker is installed at a fixed commit ([pins.json](src/lean_certify/pins.json)). A checker that is missing is reported as `NOT_RUN` and fails the check. No other checker takes its place.

## Limits

- A certified theorem is proved. Whether its statement says what you meant is for you to judge, and so is whether its definitions match the real system.
- One export holds all selected theorems. If one of them uses `sorry`, `native_decide` or a project axiom, Doppio and con-leche decline the export as a whole. `lean-certify audit` names those theorems, and you can check the others by name.
- Lean 4.35.0 and later bring the exporter. For 4.15 to 4.34, run `lean-certify doctor --install exporter`; only the versions in `pins.json` work.
- leap documents support for Lean 4.35 to 4.37. It does not read exports from 4.38 (`UNSUPPORTED`), and with 4.34 our example theorem about strings runs into the time limit (`TIMEOUT`).
- All selected modules are imported together. Modules that define the same name, such as two programs with a `main`, have to be checked in separate runs.
- The memory limit is sampled, so a program can exceed it for some milliseconds.

[docs/trust.md](docs/trust.md) says what a result rests on. [docs/interfaces.md](docs/interfaces.md) defines the verdicts. The result format has a [JSON Schema](src/lean_certify/result.schema.json).

License: BSD 3-Clause.
