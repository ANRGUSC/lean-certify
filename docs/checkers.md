# Which checker to use

Measured on 2026-12-25 on GitHub's 4-core runners. The numbers come from [benchmarks/results](../benchmarks/results); `python3 benchmarks/summarize.py` prints these tables again.

## Recommendation

- **First checker: Doppio.** It accepted every module that uses only Lean's standard axioms, got no Arena test wrong, and was the fastest on nearly all of our projects with one thread. It is an unsupported research preview, so do not make it the only gate.
- **Second checker: nanoda** for projects on Lean 4.26 to 4.37, which is most of ours. It shares no code or design with Doppio. It has no soundness proof.
- **leap** is the alternative second checker on Lean 4.35 to 4.37. It is faster than nanoda, and its engine has a soundness proof. The version pinned here cannot read Lean 4.38.
- **con-leche, con-ron and con-agua are not a second opinion on Doppio.** All four rest on con-leche's rules.
- **If a checker declines,** report it as declined and look at the axioms. Do not count another checker of the same lineage instead.

By project: use Doppio with nanoda, except in `antt2lean`. `rv2lean`, `stateright-tl`, `wasm2lean`, `verilog2lean`, `python-lean`, `arm2lean` and `cortexm2lean` can add leap. `antt2lean` is on Lean 4.19, which nanoda and leap do not support reliably, so only Doppio is left, and only for theorems that need little arithmetic. `wasm2lean`'s `Showcase.Arith` uses compiled computation, so nothing can certify it under the standard axioms. cLEANsheet has no theorems worth certifying.

## Coverage of our projects

Modules accepted. Each module is exported by itself at the project's own commit and Lean version.

| Project | Lean | Exported | Theorems | doppio | con-leche | con-ron | con-agua | leap-3.1 | nanoda | bee-lean |
|---|---|---|---|---|---|---|---|---|---|---|
| antt2lean | 4.19.0 | 2/2 | 13 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| arm2lean | 4.37.1 | 3/3 | 21 | 3 | 3 | 3 | 3 | 3 | 3 | 3 |
| cortexm2lean | 4.37.1 | 2/2 | 24 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| proof-rosetta | 4.37.1 | 2/2 | 63 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| python-lean | 4.36.0 | 49/49 | 486 | 49 | 49 | 49 | 49 | 49 | 49 | 49 |
| rv2lean | 4.35.0 | 52/52 | 574 | 52 | 52 | 52 | 52 | 52 | 52 | 52 |
| stateright-tl | 4.36.0 | 24/24 | 699 | 24 | 24 | 24 | 24 | 24 | 24 | 24 |
| verilog2lean | 4.35.0 | 17/17 | 606 | 17 | 17 | 17 | 17 | 17 | 17 | 17 |
| wasm2lean | 4.37.1 | 54/55 | 2273 | 53 | 53 | 53 | 53 | 54 | 53 | 54 |

205 modules, 4759 theorems

The one module that was not exported, `Wasm2Lean.IndexedInvoke`, is not part of that project's default build. `leap-3.1` is leap's main branch, which reads export format 3.1. leap and bee-lean also accept the module that uses compiled computation, because they do not refuse additional axioms. For `antt2lean` and `proof-rosetta` two self-contained files were wrapped in a project.

## Correctness

The [Lean Kernel Arena](https://github.com/leanprover/lean-kernel-arena) at `933727a` has 506 small tests with known outcomes.

| Checker | Right | Declined | Wrong | of these, accepted a bad proof | Error or timeout | Either answer allowed |
|---|---|---|---|---|---|---|
| doppio | 483 | 11 | 0 | 0 | 0 | 12 |
| con-leche | 483 | 11 | 0 | 0 | 0 | 12 |
| con-ron | 482 | 11 | 0 | 0 | 1 | 12 |
| con-agua | 483 | 11 | 0 | 0 | 0 | 12 |
| leap-kernel | 488 | 6 | 1 | 0 | 2 | 9 |
| bee-lean | 492 | 1 | 1 | 0 | 0 | 12 |
| official | 466 | 31 | 0 | 0 | 1 | 12 |

- No checker accepted a bad proof.
- `leap-kernel` is the Arena's version of leap, for Lean 4.38. It rejected one valid file with an unusual name and ran out of time on two.
- nanoda and leap's main branch could not be tested this way: the tests use export format 3.2. nanoda declines it. leap reports status 1, which means "rejected", so lean-certify tests the format before it runs leap.

**Older Lean versions** (ordinary arithmetic, `Demo.Basic`):

| Lean | doppio, con-leche | leap | nanoda |
|---|---|---|---|
| 4.19, 4.22 | declined | rejected a valid proof | rejected a valid proof |
| 4.26 | declined | rejected a valid proof | accepted |
| 4.27, 4.28 | declined | out of memory | accepted |
| 4.29 to 4.32 | accepted | out of memory | accepted |
| 4.35, 4.37 | accepted | accepted | accepted |

lean-certify therefore reports leap before 4.35 and nanoda before 4.26 as `UNSUPPORTED`.

## Speed

Seconds to check all modules of a project one after the other, as medians of 5 runs. Only modules that every checker accepts are counted.

| Project | Modules | doppio | con-leche | con-ron | con-agua | leap-3.1 | nanoda | bee-lean |
|---|---|---|---|---|---|---|---|---|
| antt2lean | 2 | 0.1 | 0.0 | 0.1 | 0.1 | 0.0 | 0.0 | 0.0 |
| arm2lean | 3 | 0.3 | 1.3 | 1.1 | 1.6 | 0.4 | 1.1 | 0.8 |
| cortexm2lean | 2 | 0.2 | 0.4 | 0.4 | 0.5 | 0.2 | 0.3 | 0.3 |
| proof-rosetta | 2 | 0.2 | 0.6 | 0.4 | 0.6 | 0.1 | 0.5 | 0.4 |
| python-lean | 49 | 6.4 | 31.6 | 25.2 | 34.8 | 26.5 | 51.5 | 17.4 |
| rv2lean | 52 | 3.1 | 11.8 | 12.2 | 17.2 | 4.5 | 10.6 | 11.3 |
| stateright-tl | 24 | 4.5 | 30.1 | 22.0 | 30.0 | 7.6 | 31.3 | 14.5 |
| verilog2lean | 17 | 1.9 | 10.3 | 8.4 | 12.0 | 3.0 | 9.0 | 5.8 |
| wasm2lean | 53 | 5.8 | 22.9 | 19.7 | 24.0 | 7.5 | 21.1 | 11.7 |

Doppio and bee-lean use one thread, the others up to four. Projects ran on different machines, so compare within a row only.

**Mathlib**, Lean 4.38.0-rc1. All four accepted it:

| Checker | mathlib (6.74 GB) | Threads | CPU s | GiB | Runs |
|---|---|---|---|---|---|
| doppio | 60.8 | 1 | 56.3 | 10.7 | 3 |
| con-ron | 195.0 | 4 | 629.7 | 4.4 | 3 |
| leap-kernel | 38.1 | 4 | 125.3 | 3.3 | 3 |
| bee-lean | 80.6 | 1 | 80.4 | 10.9 | 3 |

Doppio's authors report 55.76 s and 10.65 GiB on another machine. leap is faster in wall time with four threads, and Doppio needs less than half the CPU time. con-leche, con-agua and nanoda were not run on Mathlib.

**Lean's `Std`:**

| Checker | std (0.70 GB) | Threads | CPU s | GiB | Runs |
|---|---|---|---|---|---|
| doppio | 3.1 | 1 | 3.1 | 2.6 | 3 |
| con-leche | 31.8 | 4 | 123.4 | 0.8 | 3 |
| con-ron | 20.9 | 4 | 67.8 | 0.7 | 3 |
| con-agua | 26.7 | 4 | 89.1 | 1.5 | 3 |
| leap-kernel | 5.1 | 4 | 17.4 | 0.6 | 3 |
| nanoda | DECLINED | 4 | 0.0 | 0.0 | 1 |
| bee-lean | 6.7 | 1 | 6.7 | 1.7 | 3 |

Instruction counts were not measured, because GitHub's runners do not allow it.

## What is proved about each checker

| Checker | Proved | Not covered |
|---|---|---|
| Doppio | If this exact executable (by SHA-256) accepts a file, con-leche's checker accepts the declarations in it (`Doppio.sound`) | The x86-64 model, Linux, and that rejections are right |
| con-leche | An accepted file has a model in set theory, so it proves no `False` (`main_json_model`, `main_no_False`) | Lean's compiler and runtime |
| con-ron | What the Rust checker accepts, con-leche accepts | The translation from Rust, `rustc`, the driver that reads the file |
| con-agua | The same for its assembly | The x86-64 model, the assembler, a small C program that reads the file |
| leap | Its Rust engine is sound and consistent, as the leap toolchain calls it | The export reader and command line used here, `rustc` |
| nanoda, bee-lean | Nothing | Everything |

We read the statements of Doppio's and con-leche's theorems. The rows for con-ron, con-agua and leap follow their authors' descriptions. No proof was rebuilt.

## Not done

- con-panqueque: its build had not finished after 20 minutes, so it was left out.
- lojok, diesis and aitp: the Arena does not mark them as verified, and they were not measured.
- Whole-project exports and incremental checking were not measured.
