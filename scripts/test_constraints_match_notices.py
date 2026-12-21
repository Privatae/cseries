#!/usr/bin/env python3
"""constraints.txt pins exactly the Python packages THIRD-PARTY-NOTICES.md
section 3 names, at the same versions.

The kernel image installs requirements.txt under constraints.txt
(Dockerfile.linux), and the smoke test checks the built image against section
3 (scripts/check_notices_wheel_versions.py). Without the pins, what the image
installs depended on the build cache and the day it was built, so the notices
could describe a different image from the one that ships. This gate keeps the
two files saying the same thing, so a version moves in both or in neither.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_notices_wheel_versions as C  # noqa: E402

FAILS = []


def check(cond, what, detail=""):
    print(("PASS  " if cond else "FAIL  ") + what + ("" if cond else f"  {detail}"))
    if not cond:
        FAILS.append(what)


def pins(text):
    out = {}
    for ln in text.splitlines():
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", ln)
        out[C.canon(m.group(1)) if m else ln] = m.group(2) if m else None
    return out


def compare(notices_text, constraints_text):
    want = {C.canon(n): v for n, v, _ in C.section3(notices_text) if C.canon(n) != "cpython"}
    have = pins(constraints_text)
    bad = sorted(k for k, v in have.items() if v is None)
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    differ = sorted(f"{k}: notices {want[k]}, constraints {have[k]}"
                    for k in set(want) & set(have) if want[k] != have[k])
    return bad, missing, extra, differ


def main():
    notices = open(os.path.join(ROOT, "THIRD-PARTY-NOTICES.md"), encoding="utf-8").read()
    cons = open(os.path.join(ROOT, "constraints.txt"), encoding="utf-8").read()
    bad, missing, extra, differ = compare(notices, cons)
    check(not bad, "every constraints.txt line is name==version", bad)
    check(len(C.section3(notices)) > 50, "section 3 parses to its package entries", len(C.section3(notices)))
    check(not missing, "every package section 3 names is pinned", missing)
    check(not extra, "constraints.txt pins nothing section 3 does not name", extra)
    check(not differ, "each pin is the version section 3 gives", differ)
    dockerfile = open(os.path.join(ROOT, "Dockerfile.linux"), encoding="utf-8").read()
    check("-c /build/constraints.txt" in dockerfile and re.search(r"^COPY requirements\.txt constraints\.txt /build/", dockerfile, re.M),
          "Dockerfile.linux installs requirements.txt under constraints.txt")
    # the comparison itself refuses a moved version and a missing pin
    moved = re.sub(r"^jiter==\S+$", "jiter==0.0.1", cons, flags=re.M)
    check(compare(notices, moved)[3], "a pin that differs from section 3 is refused")
    dropped = re.sub(r"^jiter==\S+\n", "", cons, flags=re.M)
    check("jiter" in compare(notices, dropped)[1], "a package section 3 names but constraints.txt drops is refused")
    print()
    if FAILS:
        print(f"FAIL: {len(FAILS)} check(s)")
        return 1
    print("PASS constraints_match_notices")
    return 0


if __name__ == "__main__":
    sys.exit(main())
