"""Run one external program under a time and a memory limit, and measure it."""

from __future__ import annotations

import os
import resource
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

OUTPUT_LIMIT = 64 * 1024 * 1024
POLL_SECONDS = 0.02  # reached after a few shorter waits


@dataclass
class Run:
    exit_status: int | None  # None when a signal ended the program
    signal: str | None
    limit_hit: str | None  # "time", "memory", "output" or None
    wall_seconds: float
    cpu_seconds: float
    peak_rss_bytes: int | None  # sampled; None when the program ended before the first sample


def physical_memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def _peak(pid: int) -> int:
    """Peak resident memory so far. (`ru_maxrss` would include this process from before the exec.)"""
    try:
        text = Path(f"/proc/{pid}/status").read_text()
        return int(text.split("VmHWM:", 1)[1].split()[0]) * 1024
    except (OSError, IndexError, ValueError):
        return 0


def _limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run(cmd, *, cwd: Path, stdout: Path, stderr: Path, timeout: float, memory: int,
        env: dict | None = None, stdin: Path | None = None, output_limit: int | None = OUTPUT_LIMIT) -> Run:
    """Memory is resident memory, sampled: checkers reserve far more address space than they use."""
    start = time.monotonic()
    with open(stdout, "wb") as out, open(stderr, "wb") as err, open(stdin or os.devnull, "rb") as inp:
        p = subprocess.Popen(cmd, cwd=cwd, stdin=inp, stdout=out, stderr=err, env=env,
                             start_new_session=True, preexec_fn=_limits)
        hit, peak, wait = None, 0, 0.001
        try:
            while True:
                pid, status, usage = os.wait4(p.pid, os.WNOHANG)
                if pid:
                    break
                peak = max(peak, _peak(p.pid))
                if hit is None:
                    if peak > memory:
                        hit = "memory"
                    elif time.monotonic() - start > timeout:
                        hit = "time"
                    elif output_limit and max(stdout.stat().st_size, stderr.stat().st_size) > output_limit:
                        hit = "output"
                    if hit:
                        os.killpg(p.pid, signal.SIGKILL)
                time.sleep(wait)
                wait = min(wait * 1.5, POLL_SECONDS)
        except BaseException:
            os.killpg(p.pid, signal.SIGKILL)
            os.waitpid(p.pid, 0)
            p.returncode = -9
            raise
    code = os.waitstatus_to_exitcode(status)
    p.returncode = code
    # A program that finished before the kill reached it still finished.
    if code != -signal.SIGKILL:
        hit = None
    return Run(
        exit_status=code if code >= 0 else None,
        signal=signal.Signals(-code).name if code < 0 else None,
        limit_hit=hit,
        wall_seconds=round(time.monotonic() - start, 3),
        cpu_seconds=round(usage.ru_utime + usage.ru_stime, 3),
        peak_rss_bytes=peak or None,
    )
