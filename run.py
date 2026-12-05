#!/usr/bin/env python3
"""Cross-platform bootstrap used by the Makefile (and usable without make).

    python3 run.py run          pinned install into .venv + end-to-end demo
    python3 run.py app          start Argus Studio, the web app, on http://localhost:8000
    python3 run.py test         full test suite
    python3 run.py test-fast    fast suite (used by the mutation harness)
    python3 run.py <tool>       bench | latency | sensitivity | mutate

Installs EXACT pins with --no-deps and then runs `pip check`, so an unpinned or
missing dependency fails the build immediately instead of being resolved
silently. Uses only the standard library.
"""
from __future__ import annotations

import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
VPY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAMP = VENV / ".installed"
REQS = [ROOT / "requirements.txt", ROOT / "requirements-dev.txt"]


def sh(*args: str, env: dict | None = None) -> None:
    print("+", " ".join(args), flush=True)
    r = subprocess.run(args, cwd=ROOT, env=env)
    if r.returncode:
        sys.exit(r.returncode)


def ensure_env() -> dict:
    if sys.version_info < (3, 10):
        sys.exit(f"Python >= 3.10 required, found {sys.version.split()[0]}")
    stale = not STAMP.exists() or any(p.stat().st_mtime > STAMP.stat().st_mtime for p in REQS)
    if not VPY.exists():
        print(f"+ creating virtualenv {VENV}", flush=True)
        venv.create(VENV, with_pip=True)
        stale = True
    if stale:
        sh(str(VPY), "-m", "pip", "install", "--disable-pip-version-check", "-q", "--no-deps", "-r", "requirements-dev.txt")
        sh(str(VPY), "-m", "pip", "check")
        STAMP.write_text("ok\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("ARGUS_HYPOTHESIS_PROFILE", "ci")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def main(argv: list[str]) -> None:
    target = argv[0] if argv else "run"
    extra = argv[1:]
    env = ensure_env()
    py = str(VPY)
    if target == "install":
        return
    if target == "run":
        sh(py, "-m", "argus", "lint", env=env)
        sh(py, "-m", "argus", "demo", "--calls", "5000", "--seed", "7", "--out", "out/demo", *extra, env=env)
        sh(py, "-m", "argus", "verify-audit", "out/demo/audit.jsonl", env=env)
        sh(py, "-m", "argus", "replay", "out/demo/sample_calls.jsonl", "--audit", "out/demo/audit.jsonl", env=env)
    elif target == "app":
        sh(py, "-m", "argus", "serve", *extra, env=env)
    elif target == "test":
        sh(py, "-m", "pytest", *extra, env=env)
    elif target == "test-fast":
        env["ARGUS_HYPOTHESIS_PROFILE"] = "fast"
        sh(py, "-m", "pytest", "-m", "not slow", "-x", *extra, env=env)
    elif target in ("bench", "latency", "sensitivity", "mutate"):
        sh(py, str(ROOT / "tools" / f"{target}.py"), *extra, env=env)
    elif target == "argus":
        sh(py, "-m", "argus", *extra, env=env)
    else:
        sys.exit(f"unknown target {target!r}; see the docstring at the top of run.py")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:  # Ctrl+C stops the web app: exit quietly, not with a traceback
        sys.exit(130)
