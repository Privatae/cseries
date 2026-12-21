#!/usr/bin/env python3
"""The notices name the versions the image has.

Section 3 of THIRD-PARTY-NOTICES.md lists the Python software in the kernel
image with the version it was written for, and the files it points at (the
Rust crates a native wheel compiles in, the C libraries it links, the licence
text) are those of that version. A package that requirements.txt does not pin
(jiter, pydantic_core, rpds-py, watchfiles, hf-xet, ... come in through other
packages) installs at whatever version is newest when the image is built, so a
notices file written from an earlier build can name a version the image does
not have. Measured: the notices named jiter 0.19.0 while pip resolved the
requirements to jiter 0.21.0 (uploaded 2026-12-17), whose wheel compiles in 41
crates, not 33.

This reads the installed versions out of the built image itself
(importlib.metadata) and compares them with section 3, line by line. It exits 1
and names every package whose two versions differ, and every package section 3
lists that the image does not have. It runs inside the image, in the release's
smoke test (scripts/smoke_test.sh), where the answer is the real one:

    docker exec <kernel container> python3 -I /app/scripts/check_notices_wheel_versions.py

Another file, or another environment, can be named (a site-packages directory
made with `pip install --target`; the interpreter's own version is then not
checked):

    python3 -I scripts/check_notices_wheel_versions.py NOTICES.md --path DIR

When it fails, regenerate the entries that moved (scripts/crate_notices.py for
a Rust wheel, third_party/licenses/SOURCES.md sections 13 and 14 say how) and
section 3's line for each, then run scripts/test_compiled_crate_notices.py.

Standard library only: the image's own Python runs it, with no other file of
scripts/.
"""
import importlib.metadata as md
import platform
import re
import sys

NOTICES_IN_IMAGE = "/app/third_party/THIRD-PARTY-NOTICES.md"

# Section 3 must name these, whatever else it does: each has a file of its own
# in third_party/licenses keyed to its version (the Rust crates it compiles in,
# the C libraries it links). A change to the line format that made the parser
# read none of them would otherwise pass this gate with nothing compared.
REQUIRED = (
    "cffi", "cryptography", "curl-cffi", "fastuuid", "hf-xet", "httptools", "jiter", "lxml", "pydantic-core",
    "pynacl", "pytakumi", "rpds-py", "tiktoken", "tokenizers", "tree-sitter-language-pack", "uvloop", "watchfiles",
)

# "- jiter 0.21.0: MIT; ..." — a package and the version section 3 gives. The
# entries that are not Python packages (the age binary, a font, the grammars)
# are not written this way and are not read.
ENTRY = re.compile(r"^- (\S+) (\S+?): ")


def canon(name: str) -> str:
    """The name pip and importlib.metadata treat as the same package
    (PEP 503): case and runs of - _ . do not matter."""
    return re.sub(r"[-_.]+", "-", name).lower()


def section3(text: str) -> list[tuple[str, str, int]]:
    """(name, version, line number) of each entry in section 3, as written."""
    start = re.search(r"^### 3\. ", text, re.M)
    if not start:
        return []
    end = re.search(r"^### 4\. ", text[start.end():], re.M)
    body = text[start.start():start.end() + end.start()] if end else text[start.start():]
    first = text[:start.start()].count("\n")
    out = []
    for i, ln in enumerate(body.splitlines()):
        m = ENTRY.match(ln)
        if m:
            out.append((m.group(1), m.group(2), first + i + 1))
    return out


def installed(paths=None) -> dict[str, str]:
    """canonical name -> version of every distribution in the interpreter (or
    in the given directories)."""
    have: dict[str, str] = {}
    for d in md.distributions(path=list(paths)) if paths else md.distributions():
        name = d.metadata["Name"]
        if name:
            have.setdefault(canon(name), d.version)
    return have


def problems(entries, have: dict[str, str], python_version: str | None, label: str = "THIRD-PARTY-NOTICES.md") -> list[str]:
    """What differs between section 3 and the image, one line each, naming the
    package and both versions. python_version None: the interpreter is not the
    image's, so the CPython entry is not compared."""
    out = []
    listed = {canon(n) for n, _v, _l in entries}
    for req in REQUIRED:
        if req not in listed:
            out.append(f"section 3 has no entry for {req}: the entries could not be read, or it was dropped")
    for name, version, line in entries:
        if canon(name) == "cpython":
            if python_version is not None and python_version != version:
                out.append(f"{name}: {label} (line {line}) says {version}, the image has {python_version}")
            continue
        got = have.get(canon(name))
        if got is None:
            out.append(f"{name}: {label} (line {line}) lists {version}, the image has no such package")
        elif got != version:
            out.append(f"{name}: {label} (line {line}) says {version}, the image has {got}")
    return out


def main(argv: list[str]) -> int:
    paths, files = [], []
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--path":
            if not args:
                print("--path needs a directory", file=sys.stderr)
                return 2
            paths.append(args.pop(0))
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            files.append(a)
    if len(files) > 1:
        print("one notices file at most", file=sys.stderr)
        return 2
    path = files[0] if files else NOTICES_IN_IMAGE
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as e:
        print(f"FAIL  cannot read {path}: {e}")
        return 1
    entries = section3(text)
    bad = problems(entries, installed(paths), None if paths else platform.python_version(), path)
    if bad:
        print(f"FAIL  section 3 of {path} does not match the image ({len(bad)}):")
        for b in bad:
            print("      " + b)
        return 1
    print(f"OK    section 3 of {path}: {len(entries)} entries, every package at the version the image has")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
