"""Print the tables of docs/checkers.md from benchmarks/results. Medians over the runs of each file."""
import collections, json, statistics as st
from pathlib import Path

R = Path(__file__).resolve().parent / "results"
ORDER = ["doppio", "con-leche", "con-ron", "con-agua", "leap-3.1", "leap-kernel", "nanoda", "bee-lean", "official"]


def load(name):
    return json.loads((R / f"{name}.json").read_text())


def table(head, rows):
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for r in rows:
        print("| " + " | ".join(map(str, r)) + " |")
    print()


def grouped(d):
    runs, verdicts = collections.defaultdict(list), {}
    for r in d["runs"]:
        runs[r[0], r[1]].append(r)
        verdicts[r[0], r[1]] = r[3]
    return runs, verdicts


print("## Arena tests\n")
rows = []
for c in ORDER:
    if (R / f"conformance-{c}.json").exists():
        d = load(f"conformance-{c}")["results"]
        n = collections.Counter(r[2] for r in d)
        bad = [r[0] for r in d if r[2] == "incorrect" and r[1] == "accepted"]
        rows.append([c, n["correct"], n["declined"], n["incorrect"], len(bad), n["error"], n["either"]])
table(["Checker", "Right", "Declined", "Wrong", "of these, accepted a bad proof", "Error or timeout", "Either answer allowed"], rows)

print("## Coverage: modules accepted / exported\n")
rows, times = [], []
cs = [c for c in ORDER if c not in ("official", "leap-kernel")]
total = collections.Counter()
for f in sorted(R.glob("project-*.json")):
    d = json.loads(f.read_text())
    runs, v = grouped(d)
    ok = [e for e in d["exports"] if not e.get("problem")]
    lean = next(e["lean"] for e in ok).split(":v")[1]
    rows.append([d["name"], lean, f"{len(ok)}/{len(d['exports'])}", sum(e["theorems"] for e in ok)]
                + [sum(v[e["module"], c] == "ACCEPTED" for e in ok) for c in cs])
    total["m"] += len(ok); total["t"] += sum(e["theorems"] for e in ok)
    both = [e["module"] for e in ok if all(v[e["module"], c] == "ACCEPTED" for c in cs)]
    times.append([d["name"], len(both)] + [f"{sum(st.median(r[5] for r in runs[m, c]) for m in both):.1f}" for c in cs])
table(["Project", "Lean", "Exported", "Theorems"] + cs, rows)
print(total["m"], "modules,", total["t"], "theorems\n")

print("## Seconds to check all of a project's modules, one after the other\n")
table(["Project", "Modules"] + cs, times)

print("## Large libraries: median seconds / peak GiB\n")
for name in ("library", "mathlib"):
    if (R / f"{name}.json").exists():
        d = load(name)
        runs, v = grouped(d)
        for e in d["exports"]:
            table(["Checker", f"{e['module']} ({e['bytes'] / 1e9:.2f} GB)", "Threads", "CPU s", "GiB", "Runs"],
                  [[c, f"{st.median(r[5] for r in runs[e['module'], c]):.1f}" if v[e["module"], c] == "ACCEPTED" else v[e["module"], c],
                    d["checkers"][c]["threads"], f"{st.median(r[6] for r in runs[e['module'], c]):.1f}", f"{max(r[7] for r in runs[e['module'], c]) / 2**30:.1f}",
                    len(runs[e["module"], c])] for c in ORDER if (e["module"], c) in v])
