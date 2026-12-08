#!/usr/bin/env python3
"""Every pip install in a sidecar image is hash-locked: nothing is resolved at build.

The claude-code harness installed the Claude Agent SDK wheel (sha256-pinned)
with a plain `pip install`, so pip resolved the SDK's own dependencies from
PyPI on build day: two builds of the same source could carry different code,
and a changed dependency went in unseen. They now come from
sidecars/harness-claude-code/requirements.txt, hash-locked, installed in
hash-checking mode with no resolver.

  1. Every `pip install` in a sidecar Dockerfile either runs in hash-checking
     mode (--require-hashes) or installs from no index (--no-index, a file
     the same RUN downloaded hash-checked).
     In hash-checking mode pip refuses any dependency the lock does not
     list with a hash, so nothing beside the lock can come in.
  2. Each requirements file a sidecar installs from pins every package to one
     version and gives each at least one sha256.

Reads the files only. Container-free: APP_ROOT=<repo> python3 scripts/test_sidecar_pip_hash_locked.py
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
SIDECARS = ROOT / "sidecars"

failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def pip_installs(text: str) -> list[str]:
    """Each `pip install ...` command of the Dockerfile's RUN lines, continuations joined."""
    joined = re.sub(r"\\\n", " ", text)
    out = []
    for line in joined.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for cmd in re.split(r"&&|;|\|\|", line):
            if re.search(r"\bpip3?\s+install\b|\bpip\s+--python\s+\S+\s+install\b", cmd):
                out.append(" ".join(cmd.split()))
    return out


def install_problem(cmd: str) -> str | None:
    if "--no-index" in cmd:
        return None
    if "--require-hashes" not in cmd:
        return "resolves from an index without hash checking"
    return None


def lock_problems(path: Path) -> list[str]:
    text = re.sub(r"\\\n", " ", path.read_text(encoding="utf-8"))
    bad, n = [], 0
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        n += 1
        name = line.split()[0]
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[^\]]+\])?==[^=\s]+$", name):
            bad.append(f"{name}: not pinned to one version")
        if not re.search(r"--hash=sha256:[0-9a-f]{64}", line):
            bad.append(f"{name}: no sha256")
    if n == 0:
        bad.append("lists no packages")
    return bad


def main() -> int:
    check(install_problem('pip install --no-cache-dir "$WHL"') is not None,
          "self-test: a plain pip install of a wheel (deps from the index) is refused")
    check(install_problem("pip install --require-hashes -r /tmp/r.txt") is None,
          "self-test: a hash-checked install from a lock passes")
    dockerfiles = sorted(SIDECARS.glob("*/Dockerfile"))
    check(len(dockerfiles) >= 10, f"found the sidecar Dockerfiles ({len(dockerfiles)})")
    seen = 0
    for df in dockerfiles:
        text = df.read_text(encoding="utf-8", errors="replace")
        rel = df.relative_to(ROOT)
        for cmd in pip_installs(text):
            seen += 1
            why = install_problem(cmd)
            check(why is None, f"{rel}: {cmd[:110]}" + (f" -- {why}" if why else ""))
        for src in re.findall(r"^COPY\s+(?:--\S+\s+)*(\S*requirements[^\s/]*\.txt)\s", text, re.M):
            # Paths are relative to the build context: the repo root for the
            # Dockerfiles that COPY from sidecars/, the sidecar's own directory else.
            lock = (ROOT / src) if src.startswith("sidecars/") else (df.parent / src)
            check(lock.is_file(), f"{rel}: installs from {src}, which exists")
            if lock.is_file():
                probs = lock_problems(lock)
                check(not probs, f"{lock.relative_to(ROOT)}: every package exact and hash-locked"
                      + (f" -- {probs[:3]}" if probs else ""))
    check(seen >= 10, f"found the sidecars' pip installs ({seen})")
    cc = (SIDECARS / "harness-claude-code" / "Dockerfile").read_text(encoding="utf-8")
    check("COPY sidecars/harness-claude-code/requirements.txt" in cc and "pip check" in cc,
          "the claude-code harness installs the SDK's dependencies from its lock and runs pip check")
    if failures:
        print(f"\nFAIL sidecar_pip_hash_locked: {len(failures)} check(s)")
        return 1
    print("\nPASS sidecar_pip_hash_locked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
