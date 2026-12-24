# Shared interfaces (v0)

These rules bind `lean-certify` and `verified-opt`. Change them in a commit of their own that names every field affected.

## Checker verdicts

Record one verdict per checker per export. Keep the raw exit status and output beside it.

| Verdict | Meaning |
|---|---|
| `ACCEPTED` | The checker read the whole export and accepted it |
| `REJECTED` | The checker says a declaration is wrong |
| `DECLINED` | The checker ran and gave no verdict, for example on an unsupported axiom |
| `UNSUPPORTED` | A compatibility check ruled the input out before the checker ran |
| `EXPORT_FAILED` | No complete export exists |
| `TIMEOUT` | The time limit ended the run |
| `RESOURCE_LIMIT` | Memory or a checker table ran out |
| `CHECKER_ERROR` | A crash, a bad command line or output that cannot be interpreted |
| `NOT_RUN` | The checker was requested and not run |

`DISAGREEMENT` is a property of a set of runs: one checker accepted and another rejected the same export digest. A decline is not a disagreement.

Doppio exit statuses: 0 `ACCEPTED`, 1 `REJECTED`, 2 `DECLINED`, 3 `RESOURCE_LIMIT`, 125 `CHECKER_ERROR`. A signal or any other status is `CHECKER_ERROR`. An adapter maps an exit status only from the checker's own documentation or source.

## Rules that keep a verdict honest

1. An accepted export says nothing about a theorem that is missing from it. `leanexport` exits 0 after failing to find a requested theorem name, and Doppio accepts the nearly empty file. Before running a checker, confirm that every requested theorem is in the export and compare its statement with the one in the build.
2. Report axioms separately from the verdict. The standard set is `propext`, `Classical.choice` and `Quot.sound`. `sorryAx`, native computation and project axioms are always listed by name.
3. A required check fails on every verdict except `ACCEPTED`.
4. Never replace a requested checker with another one.
5. Doppio's guarantee is stated relative to con-leche. Their agreement is not evidence from two independent designs, so record each checker's `lineage`.

## Identity

- Toolchain: the exact `lean-toolchain` text and the output of `lean --version`.
- Export: SHA-256, size in bytes, exporter name and version, format version, root modules, requested declarations.
- Checker: name, source commit, SHA-256 of the executable, lineage.
- Source: repository URL, full commit, whether the tree was dirty.

## Benchmark record

One JSON object per run, never only an average: workload id, granularity (`theorem`, `module` or `project`), export digest, checker identity, verdict, wall seconds, CPU seconds, peak resident bytes, instructions or `null`, run index, cache state, and the runner's CPU model, core count, memory and OS. Hosted runners vary, so compare checkers only within one job.

## Verification claims

Every published claim states what was verified, against which specification, at which level (Lean function, machine semantics or executable bytes), for which digest, under which assumptions, with which tool versions, and what is still open. Label conditional and bounded results as such.
