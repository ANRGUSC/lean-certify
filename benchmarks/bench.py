"""Export module workloads and run every checker on the same files.

  bench.py project NAME PROJECT_DIR ARENA_DIR OUT.json   one ANRGUSC project
  bench.py files LABEL ARENA_DIR OUT.json REPEATS FILE...  given export files
  bench.py arena CHECKER ARENA_DIR OUT.json              conformance results of one checker
Every run is kept. Statistics belong to the reader (summarize.py)."""
import hashlib, json, os, platform, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
CHECKERS = json.loads((HERE / "checkers.json").read_text())["checkers"]
TIMEOUT, REPEATS = 300, 5


def sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def machine():
    cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "unknown")
    return {"cpu": cpu, "cores": os.cpu_count(), "memory_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
            "os": platform.platform(), "run": os.environ.get("GITHUB_RUN_ID"), "commit": os.environ.get("GITHUB_SHA")}


def load(arena):
    import yaml
    out = {}
    for name in CHECKERS:
        src = arena / "_build/checkers" / name / "src"
        if CHECKERS[name].get("only") == "arena" or not src.is_dir():
            continue
        spec = yaml.safe_load((arena / "checkers" / f"{name}.yaml").read_text())
        exe = next((src / k for k in CHECKERS[name]["keep"] if (src / k).is_file()), None)
        out[name] = {"dir": src, "run": spec["run"], "threads": spec.get("threads"), "commit": spec.get("rev"),
                     "sha256": sha(exe) if exe else None}
    return out


def measure(cmd, cwd, env, timeout):
    """Wall and CPU time and the largest resident set of any process below the shell."""
    with tempfile.TemporaryFile() as log:
        start = time.monotonic()
        p = subprocess.Popen(["bash", "-c", cmd], cwd=cwd, env=env, stdout=log, stderr=log, start_new_session=True)
        hit = []
        t = threading.Timer(timeout, lambda: (hit.append(1), os.killpg(p.pid, signal.SIGKILL)))
        t.start()
        _, status, use = os.wait4(p.pid, 0)
        wall = time.monotonic() - start
        t.cancel()
        p.returncode = os.waitstatus_to_exitcode(status)
        log.seek(0)
        text = log.read()[-400:].decode(errors="replace")
    return p.returncode, bool(hit), wall, use.ru_utime + use.ru_stime, use.ru_maxrss * 1024, text


def verdict(name, status, timed_out):
    if timed_out:
        return "TIMEOUT"
    return {0: "ACCEPTED", 1: "REJECTED", 2: "DECLINED", 3: CHECKERS[name]["three"]}.get(status, "CHECKER_ERROR")


def race(files, checkers, repeats):
    """Checkers take turns, so a slow minute on the runner touches all of them."""
    runs, notes, skip = [], {}, set()
    for i in range(repeats):
        for label, path in files:
            for name, c in checkers.items():
                if (label, name) in skip:
                    continue
                code, late, wall, cpu, rss, text = measure(c["run"], c["dir"], dict(os.environ, IN=str(path)), TIMEOUT)
                v = verdict(name, code, late)
                runs.append([label, name, i, v, code, round(wall, 4), round(cpu, 4), rss])
                if v != "ACCEPTED":
                    notes[f"{label} {name}"] = text
                    skip.add((label, name))  # one refusal is enough
        print(f"round {i + 1} of {repeats} done", flush=True)
    return runs, notes


def export_module(project, module, out):
    from lean_certify import cli
    args = cli.parser().parse_args(["audit", "--project", str(project), "--module", module])
    row = {"module": module, "granularity": "module"}
    start = time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as t:
            _, facts, _, export, file, who, rows, problem = cli._gather(args, Path(t), [], None)
            row |= {"seconds": round(time.monotonic() - start, 2), "theorems": len(rows), "exporter": who["name"],
                    "generated": sum(r["generated"] for r in rows), "problem": problem,
                    "lean": facts["toolchain"]["lean_toolchain"],
                    "axioms": {k: sum(any(a["class"] == k for a in r["axioms"]) for r in rows) for k in ("standard", "native", "sorry", "project")}}
            if export is None or problem:
                return row, None
            path = out / f"{module}.ndjson"
            shutil.copyfile(file, path)
            row |= {"sha256": export.sha256, "bytes": export.size, "declarations": export.records, "format": export.format_version()}
            return row, path
    except Exception as e:
        return row | {"problem": f"{type(e).__name__}: {e}"[:400]}, None


def describe(checkers):
    return {n: {k: v for k, v in c.items() if k not in ("dir", "run")} for n, c in checkers.items()}


def main(argv):
    kind = argv[0]
    if kind == "project":
        name, project, arena, out = argv[1], Path(argv[2]).resolve(), Path(argv[3]).resolve(), Path(argv[4])
        spec = json.loads((HERE / "projects.json").read_text())[name]
        with tempfile.TemporaryDirectory() as t:
            rows, files = [], []
            for m in spec["modules"]:
                row, path = export_module(project, m, Path(t))
                rows.append(row)
                print(m, row.get("bytes"), row.get("theorems"), row.get("problem"), flush=True)
                if path:
                    files.append((m, path))
            checkers = load(arena)
            print('checkers:', *checkers, flush=True)
            runs, notes = race(files, checkers, REPEATS)
        result = {"kind": kind, "name": name, "commit": spec["commit"], "exports": rows}
    elif kind == "files":
        label, arena, out, repeats = argv[1], Path(argv[2]).resolve(), Path(argv[3]), int(argv[4])
        global TIMEOUT
        TIMEOUT = 1800
        files = [(Path(f).stem, Path(f).resolve()) for f in argv[5:]]
        rows = [{"module": n, "granularity": "library", "sha256": sha(p), "bytes": p.stat().st_size} for n, p in files]
        checkers = load(arena)
        runs, notes = race(files, checkers, repeats)
        result = {"kind": kind, "name": label, "exports": rows}
    else:
        name, arena, out = argv[1], Path(argv[2]).resolve(), Path(argv[3])
        rows = []
        for f in sorted((arena / "_results").rglob("*.json")):
            r = json.loads(f.read_text())
            if r.get("checker") == name:
                rows.append([r["test"], r["status"], r["correctness"], r.get("exit_code"), round(r.get("wall_time") or 0, 3)])
        declined = sum(r[1] == "declined" for r in rows)
        assert any(r[2] == "correct" and r[1] == "accepted" for r in rows) or declined > 0.9 * len(rows), "the checker accepted nothing: suspect the set-up"
        out.write_text(json.dumps({"kind": kind, "name": name, "machine": machine(), "results": rows}))
        return
    result |= {"machine": machine(), "cache": "warm: every file was hashed or written just before", "checkers": describe(checkers),
               "columns": ["workload", "checker", "run", "verdict", "exit", "wall_seconds", "cpu_seconds", "peak_rss_bytes"],
               "instructions": None, "runs": runs, "notes": notes}
    out.write_text(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1:])
