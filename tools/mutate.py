"""Source-level mutation testing of the verifier itself.

Every line tagged ``# MUT: a -> b | c -> d`` in the core modules defines one
mutant per alternative: the first occurrence of ``a`` in the code part of that
line is replaced by ``b`` in a throw-away copy of the repository, and the fast
test suite is run against the copy. A mutant is KILLED if any test fails.
Target: 100% killed; survivors are listed honestly.

    python tools/mutate.py [--jobs N] [--json out/mutation.json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ["src/argus/engine.py", "src/argus/ingest.py", "src/argus/verdict.py", "src/argus/features.py"]
COPY = ["src", "tests", "policies", "data", "pyproject.toml"]
MUT = re.compile(r"#\s*MUT:\s*(.+?)\s*$")


def collect() -> list[dict]:
    muts = []
    for rel in TARGETS:
        for no, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = MUT.search(line)
            if not m:
                continue
            code = line[: m.start()]
            if not code.strip():
                continue  # a comment-only line (e.g. documentation), not a mutation point
            for alt in m.group(1).split(" | "):
                a, sep, b = alt.partition(" -> ")
                if not sep or a not in code:
                    raise SystemExit(f"{rel}:{no}: invalid mutation spec {alt!r}")
                muts.append({"file": rel, "line": no, "from": a, "to": b, "original": code.strip()})
    return muts


def run_one(i: int, mut: dict, workdir: Path) -> dict:
    dest = workdir / f"m{i:03d}"
    for item in COPY:
        src = ROOT / item
        if src.is_dir():
            shutil.copytree(src, dest / item, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / item)
    path = dest / mut["file"]
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    line = lines[mut["line"] - 1]
    cut = MUT.search(line).start()
    lines[mut["line"] - 1] = line[:cut].replace(mut["from"], mut["to"], 1) + line[cut:]
    path.write_text("".join(lines), encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(dest / "src"), ARGUS_HYPOTHESIS_PROFILE="ci", PYTHONDONTWRITEBYTECODE="1")
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-m", "not slow", "-p", "no:cacheprovider"],
                       cwd=dest, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    killer = ""
    for ln in r.stdout.splitlines():
        if ln.startswith("FAILED") or ln.startswith("ERROR"):
            killer = ln.split(" - ")[0].replace("FAILED ", "").replace("ERROR ", "")
            break
    shutil.rmtree(dest, ignore_errors=True)
    return {**mut, "killed": r.returncode != 0, "killer": killer, "seconds": round(time.perf_counter() - t0, 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--json", default=str(ROOT / "out" / "mutation.json"))
    args = ap.parse_args()
    muts = collect()
    print(f"{len(muts)} mutants from {len(TARGETS)} files, {args.jobs} parallel jobs")
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="argus-mut-") as tmp:
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda im: run_one(im[0], im[1], Path(tmp)), enumerate(muts)))
    killed = sum(r["killed"] for r in results)
    for r in results:
        tag = "KILLED  " if r["killed"] else "SURVIVED"
        print(f"{tag} {r['file']}:{r['line']:<4} {r['from']!r} -> {r['to']!r}   {r['killer']}")
    score = 100 * killed / len(results) if results else 0.0
    print(f"\nmutation score: {killed}/{len(results)} killed ({score:.1f}%) in {time.perf_counter() - t0:.0f}s")
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(json.dumps({"killed": killed, "total": len(results), "score": score, "results": results}, indent=1))
    return 0 if killed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
