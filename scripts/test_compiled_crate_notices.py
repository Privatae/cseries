#!/usr/bin/env python3
# gate-scope: whole-tree — every third_party/licenses/*-crates.txt, NOTICE and THIRD-PARTY-NOTICES.md
"""Gate: what the native wheels compile in is listed with its licence.

A native wheel in the kernel image compiles in code that THIRD-PARTY-NOTICES.md
section 3 used to cover with one line under the wheel's own licence.

Rust crates (pytakumi, tree-sitter-language-pack, hf-xet, cryptography, jiter,
pydantic_core, rpds-py, watchfiles, tiktoken, fastuuid): each wheel has
third_party/licenses/<name>-<version>-crates.txt, written by
scripts/crate_notices.py from the wheel's own SBOM, or, for tiktoken and
fastuuid, which have none, from the crate's Cargo.toml (and Cargo.lock). This
reads those files, the section 3 line of each wheel and NOTICE, runs nothing and
needs no network:

  - each file is whole: its crate count is the number it says, every text a
    crate points at is there, every text is carried by a listed crate, and the
    carriers a text names are the crates that point at it;
  - section 3 names the wheel at the version the file is for, names the file,
    and says the number of crates the file lists;
  - a crate under the MPL-2.0 alone is named in NOTICE with where its source is
    (the crates.io archive URL) and the file that holds the licence, and the
    text it points at is the Mozilla Public License;
  - a crate offered under a copyleft licence as one choice among permissive
    ones (r-efi, self_cell) has its choice recorded in NOTICE, and a crate under
    a copyleft licence with no choice fails (a person decides that one);
  - the checks can fail: a file with each of these defects is refused.

C libraries and OpenSSL (lxml: libxml2, libxslt, zlib, libiconv; uvloop: libuv;
httptools: llhttp, http-parser; PyNaCl: libsodium; cffi: libffi; cryptography:
OpenSSL), listed in NATIVE below with the version read from the wheel or its
sdist (third_party/licenses/SOURCES.md section 14 says where). For each:

  - its licence text is in third_party/licenses and is that library's (a phrase
    only that text has);
  - section 3's line for the host wheel, at the wheel's version, names the
    library at its version and the text file;
  - SOURCES.md section 14 has its row, with the version and the text file;
  - libiconv (LGPL, statically linked) has its source tarball, sha256 and text
    file in NOTICE;
  - taking any one of these away is refused (each is tried against the real
    files).

Section 3's versions against the image (scripts/check_notices_wheel_versions.py):
the release's smoke test runs that script inside the built image, where it reads
every installed package's version and fails, naming the package and both
versions, if section 3 says another. Here, its file half: section 3 is read
whole (every bullet is a package it reads, or one of the three that are not),
the packages with a crates file or a C library must be among the entries, and on
made-up installed sets (and, as the smoke test runs it, a made-up site-packages)
it passes the right versions and refuses a wrong version, a package the image
lacks, a dropped entry and another Python.

Regenerate a crates file with scripts/crate_notices.py when its wheel's version
moves; the C library versions are re-read from the wheels when section 3 is
regenerated from a built image.

    python3 scripts/test_compiled_crate_notices.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILED = []
URL = "https://static.crates.io/crates/{n}/{n}-{v}.crate"


def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  [{str(detail)[:500]}]"))
    if not cond:
        FAILED.append(label)


ROW = re.compile(r"^(\S+) (\S+): (.+?)  ((?:\[\d+\](?:, )?)+)$")
BLOCK = re.compile(r"^={72}\n\[(\d+)\] carried by (\d+):\n((?:    .*\n)+)={72}\n\n", re.M)


def parse(text: str) -> dict:
    """The parts of a *-crates.txt: title, declared count, rows
    {(name, version): (spdx, [refs])}, rows with no text, texts
    {n: (carriers, body)}."""
    title = text.splitlines()[0]
    m = re.search(r"^Crates \((\d+)\)", text, re.M)
    sec = text.split("Crates (", 1)[1].split("\nTexts (", 1)[0]
    rows, bare = {}, []
    for ln in sec.splitlines()[2:]:
        if not ln.strip():
            continue
        r = ROW.match(ln)
        if r:
            rows[(r.group(1), r.group(2))] = (r.group(3), [int(x) for x in re.findall(r"\[(\d+)\]", r.group(4))])
        else:
            bare.append(ln)
    texts = {}
    blocks = list(BLOCK.finditer(text))
    for i, b in enumerate(blocks):
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(text)
        carriers = {tuple(c.strip().split(": ", 1)[0].split(" ", 1)) for c in b.group(3).splitlines()}
        texts[int(b.group(1))] = (carriers, text[b.end():end])
    return {"title": title, "declared": int(m.group(1)) if m else None, "rows": rows, "bare": bare, "texts": texts}


def problems(text: str, notice: str, notices_md: str, fname: str) -> list[str]:
    """What is wrong with one file, in its words."""
    out = []
    p = parse(text)
    rows, texts = p["rows"], p["texts"]
    tm = re.match(r"^Rust crates compiled into (\S+) (\S+)$", p["title"])
    if not tm:
        return [f"the title line is not 'Rust crates compiled into <name> <version>': {p['title']!r}"]
    name, version = tm.groups()
    if fname != f"{name}-{version}-crates.txt":
        out.append(f"the file is named {fname}, its title says {name} {version}")
    if p["declared"] != len(rows):
        out.append(f"it says {p['declared']} crates and lists {len(rows)}")
    if p["bare"]:
        out.append(f"rows it could not read: {p['bare'][:3]}")
    for (n, v), (_spdx, refs) in rows.items():
        for r in refs:
            if r not in texts:
                out.append(f"{n} {v} points at text [{r}], which is not in the file")
    for r, (carriers, body) in texts.items():
        if not body.strip():
            out.append(f"text [{r}] is empty")
        for c in carriers:
            if tuple(c) not in rows or r not in rows[tuple(c)][1]:
                out.append(f"text [{r}] names {' '.join(c)} as a carrier, which does not point at it")
    used = {r for _s, refs in rows.values() for r in refs}
    out += [f"text [{r}] is carried by no listed crate" for r in sorted(set(texts) - used)]
    # Section 3 of THIRD-PARTY-NOTICES.md.
    pat = re.escape(name).replace(r"\-", "[-_]")
    lm = next((m for m in (re.match(rf"^- {pat} (\S+): .*", ln) for ln in notices_md.splitlines()) if m), None)
    if not lm:
        out.append(f"section 3 has no line for {name}")
    else:
        line = lm.group(0)
        if lm.group(1) != version:
            out.append(f"section 3 lists {name} at {lm.group(1)}, the file is for {version}")
        if fname not in line:
            out.append(f"section 3's line for {name} does not name {fname}")
        n = re.search(r"(\d+) crates\.io crates", line)
        if not n or int(n.group(1)) != len(rows):
            out.append(f"section 3's line for {name} says {n.group(1) if n else 'no number of'} crates.io crates, "
                       f"the file lists {len(rows)}")
    # Licences that need a word in NOTICE.
    flat = re.sub(r"\s+", " ", notice)
    for (n, v), (spdx, refs) in sorted(rows.items()):
        alts = [a.strip(" ()") for a in re.split(r"\sOR\s", spdx)]
        copyleft = [a for a in alts if re.search(r"GPL|MPL|EPL|CDDL", a)]
        if not copyleft:
            continue
        if len(alts) == 1 and "MPL-2.0" in spdx and " AND " not in spdx:
            if not re.search(rf"\b{re.escape(n)} {re.escape(v)}\b", flat):
                out.append(f"{n} {v} is MPL-2.0 and NOTICE does not name it")
            if "https://static.crates.io/crates/<name>/<name>-<version>.crate" not in flat:
                out.append("NOTICE gives no crates.io archive location for the MPL-2.0 crates")
            if f"third_party/licenses/{fname}" not in flat:
                out.append(f"NOTICE does not name {fname} as holding the MPL-2.0 text of {n}")
            if not any("Mozilla Public License" in texts[r][1] for r in refs if r in texts):
                out.append(f"{n} {v} points at no text that is the Mozilla Public License")
        elif len(alts) > 1 and len(copyleft) < len(alts):
            if not re.search(rf"(^|\s){re.escape(n)}\b[^.]*\bused under\b", flat):
                out.append(f"{n} is offered under {spdx}: NOTICE does not say which it is used under")
        else:
            out.append(f"{n} {v} is {spdx}: a copyleft licence with no permissive choice")
    return out


# ── the checks can fail ───────────────────────────────────────────────────
GOOD = """Rust crates compiled into demo 1.0
========================================================================

Crates (3), with the SPDX expression from the SBOM and their texts
------------------------------------------------------------------------
alpha 1.0.0: MIT  [1]
mplcrate 2.0.0: MPL-2.0  [2]
dual 3.0.0: MIT OR Apache-2.0 OR LGPL-2.1-or-later  [1]

Texts (2)
------------------------------------------------------------------------

========================================================================
[1] carried by 2:
    alpha 1.0.0: LICENSE
    dual 3.0.0: LICENSE
========================================================================

MIT text

========================================================================
[2] carried by 1:
    mplcrate 2.0.0: LICENSE
========================================================================

Mozilla Public License Version 2.0
"""
NOTICE_OK = ("Source: mplcrate 2.0.0 is at https://static.crates.io/crates/<name>/<name>-<version>.crate and the\n"
             "text is in third_party/licenses/demo-1.0-crates.txt.\n  - dual (a Rust crate): used under MIT.\n")
MD_OK = "- demo 1.0: MIT; also compiles in 3 crates.io crates, listed in demo-1.0-crates.txt\n"
check("a whole file with its NOTICE and section 3 line passes", problems(GOOD, NOTICE_OK, MD_OK, "demo-1.0-crates.txt") == [],
      problems(GOOD, NOTICE_OK, MD_OK, "demo-1.0-crates.txt"))
for label, bad, notice, md, want in (
        ("a count that is not the rows", GOOD.replace("Crates (3)", "Crates (4)"), NOTICE_OK, MD_OK, "says 4 crates"),
        ("a pointer at a text that is not there", GOOD.replace("alpha 1.0.0: MIT  [1]", "alpha 1.0.0: MIT  [9]"), NOTICE_OK, MD_OK, "[9]"),
        ("a text no crate carries", GOOD.replace("dual 3.0.0: MIT OR Apache-2.0 OR LGPL-2.1-or-later  [1]", "dual 3.0.0: MIT OR Apache-2.0 OR LGPL-2.1-or-later  [2]").replace("alpha 1.0.0: MIT  [1]", "alpha 1.0.0: MIT  [2]"), NOTICE_OK, MD_OK, "carried by no listed crate"),
        ("an MPL-2.0 crate NOTICE does not name", GOOD, NOTICE_OK.replace("mplcrate 2.0.0", "another 1.0.0"), MD_OK, "NOTICE does not name it"),
        ("an MPL-2.0 crate with no source location", GOOD, NOTICE_OK.replace("https://static.crates.io/crates/<name>/<name>-<version>.crate", "somewhere"), MD_OK, "no crates.io archive location"),
        ("an MPL-2.0 crate whose text is not the MPL", GOOD.replace("Mozilla Public License Version 2.0", "something else"), NOTICE_OK, MD_OK, "Mozilla Public License"),
        ("a copyleft option with no word in NOTICE", GOOD, NOTICE_OK.replace("  - dual (a Rust crate): used under MIT.\n", ""), MD_OK, "which it is used under"),
        ("copyleft with no permissive choice", GOOD.replace("MIT OR Apache-2.0 OR LGPL-2.1-or-later", "LGPL-2.1-or-later"), NOTICE_OK, MD_OK, "no permissive choice"),
        ("a section 3 line with another number", GOOD, NOTICE_OK, MD_OK.replace("3 crates.io", "5 crates.io"), "says 5 crates.io"),
        ("a section 3 line that does not name the file", GOOD, NOTICE_OK, MD_OK.replace("demo-1.0-crates.txt", "x"), "does not name"),
        ("no section 3 line", GOOD, NOTICE_OK, "", "no line for demo")):
    got = problems(bad, notice, md, "demo-1.0-crates.txt")
    check(f"refused: {label}", any(want in g for g in got), got)

# ── the committed files ───────────────────────────────────────────────────
notice = (ROOT / "NOTICE").read_text()
notices_md = (ROOT / "THIRD-PARTY-NOTICES.md").read_text()
files = sorted((ROOT / "third_party" / "licenses").glob("*-crates.txt"))
WHEELS = ("cryptography", "fastuuid", "hf-xet", "jiter", "pydantic-core", "pytakumi", "rpds-py", "tiktoken",
          "tree-sitter-language-pack", "watchfiles")
have_wheels = {re.sub(r"-\d.*$", "", f.name) for f in files}
check("a crates file for each of the ten Rust wheels", set(WHEELS) <= have_wheels, sorted(set(WHEELS) - have_wheels))
for f in files:
    got = problems(f.read_text(), notice, notices_md, f.name)
    check(f"{f.name}: whole, in section 3, and its MPL-2.0 and copyleft-option crates in NOTICE", not got, got[:6])

# ── the crate-list tool (scripts/crate_closure.py), on a made-up index ─────
sys.path.insert(0, str(ROOT / "scripts"))
import crate_closure as cc  # noqa: E402

check("cfg: linux and unix hold, windows and wasm do not",
      cc.target_ok('cfg(unix)') and cc.target_ok('cfg(target_os = "linux")') and not cc.target_ok('cfg(windows)')
      and not cc.target_ok('cfg(all(target_family = "wasm", target_os = "unknown"))')
      and cc.target_ok('cfg(not(target_has_atomic = "64"))') is False and cc.target_ok("x86_64-unknown-linux-gnu")
      and not cc.target_ok("x86_64-pc-windows-msvc"))
check("requirements: caret, tilde, exact and ranges",
      cc.req_matches("^1.2", "1.9.0") and not cc.req_matches("^1.2", "2.0.0") and cc.req_matches("^0.8", "0.8.5")
      and not cc.req_matches("^0.8", "0.9.0") and cc.req_matches("~1.2.3", "1.2.9") and not cc.req_matches("~1.2.3", "1.3.0")
      and cc.req_matches("=0.29.2", "0.29.2") and not cc.req_matches("=0.29.2", "0.29.3")
      and cc.req_matches(">=1.0, <2", "1.5.0") and not cc.req_matches("1", "1.0.0-rc1"))
_ROW = lambda v, deps, feats=None: {"vers": v, "deps": deps, "features": feats or {}, "yanked": False, "pubtime": "2026-01-01T00:00:00Z"}  # noqa: E731
_DEP = lambda n, req="^1", **k: {"name": n, "req": req, "features": [], "optional": False, "default_features": True,  # noqa: E731
                                  "target": None, "kind": "normal", **k}
_IDX = {
    "mid": {"1.0.0": _ROW("1.0.0", [_DEP("leaf"), _DEP("buildonly", kind="build"), _DEP("testonly", kind="dev"),
                                    _DEP("winonly", target="cfg(windows)"), _DEP("opt", optional=True)],
                          {"extra": ["dep:opt"]})},
    "leaf": {"1.0.0": _ROW("1.0.0", []), "1.4.0": _ROW("1.4.0", []), "2.0.0": _ROW("2.0.0", [])},
    "buildonly": {"1.0.0": _ROW("1.0.0", [])}, "testonly": {"1.0.0": _ROW("1.0.0", [])},
    "winonly": {"1.0.0": _ROW("1.0.0", [])}, "opt": {"1.0.0": _ROW("1.0.0", [])},
}
_ROOT = {"name": "app", "vers": "0.1.0", "deps": [_DEP("mid")], "features": {}}
_got = set(cc.walk(("app", "0.1.0"), _ROOT, [], lambda _p, c, r: max((v for v in _IDX[c] if cc.req_matches(r, v)), key=cc.vkey), _IDX.__getitem__))
check("crate list: normal dependencies for Linux only, no build, dev, windows or unswitched optional ones",
      _got == {("mid", "1.0.0"), ("leaf", "1.4.0")}, _got)
_got = set(cc.walk(("app", "0.1.0"), {**_ROOT, "deps": [_DEP("mid", features=["extra"])]}, [], lambda _p, c, r: max((v for v in _IDX[c] if cc.req_matches(r, v)), key=cc.vkey), _IDX.__getitem__))
check("crate list: a feature switches an optional crate on", ("opt", "1.0.0") in _got, _got)
_got = cc.resolve_newest(("app", "0.1.0"), _ROOT, [], _IDX.__getitem__, "2026-06-01T00:00:00Z")
check("crate list with no lock: the newest release of the compatible group", _got.get(("leaf", "1.4.0")) is not None and ("leaf", "2.0.0") not in _got, _got)

# ── C libraries and OpenSSL ───────────────────────────────────────────────
# (section 3 wheel, its version, [(library, version, text file, a phrase only that text has)])
NATIVE = (
    ("lxml", "6.2.1", (("libxml2", "2.14.6", "libxml2-2.14.6.Copyright", "Daniel Veillard"),
                       ("libxslt", "1.1.43", "libxslt-1.1.43.Copyright", "Thomas Broyer"),
                       ("zlib", "1.4", "zlib-1.4.LICENSE", "Jean-loup Gailly and Mark Adler"),
                       ("libiconv", "1.18", "libiconv-1.18.COPYING.LIB", "GNU LESSER GENERAL PUBLIC LICENSE"))),
    ("uvloop", "0.24.0", (("libuv", "1.53.0", "libuv-1.53.0.LICENSE", "libuv project contributors"),)),
    ("httptools", "0.9.0", (("llhttp", "9.4.3", "llhttp-9.4.3.LICENSE", "Fedor Indutny"),
                            ("http-parser", "2.9.4", "http-parser-2.9.4.LICENSE-MIT", "Joyent, Inc."))),
    ("PyNaCl", "1.5.0", (("libsodium", "1.0.18", "libsodium-1.0.18.LICENSE", "Colin Percival"),)),
    ("cffi", "2.1.1", (("libffi", "3.4.6", "libffi-3.4.6.LICENSE", "Anthony Green"),)),
    ("cryptography", "50.0.2", (("OpenSSL", "4.0.3", "openssl-4.0.3.LICENSE", "Apache License"),)),
)
LIBICONV_URL = "https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.18.tar.gz"
LIBICONV_SHA = "3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8"


def native_problems(notices_md: str, notice: str, sources_md: str, texts: dict) -> list[str]:
    """What is missing for the C libraries and OpenSSL, in its words. texts is
    {file name: text} of third_party/licenses."""
    out = []
    flat = re.sub(r"\s+", " ", notice)
    sec14 = sources_md.split("## 14.", 1)[1] if "## 14." in sources_md else ""
    for wheel, wver, libs in NATIVE:
        line = next((ln for ln in notices_md.splitlines() if ln.startswith(f"- {wheel} ")), "")
        if not line.startswith(f"- {wheel} {wver}:"):
            out.append(f"section 3 has no line for {wheel} {wver}")
        for lib, ver, fname, phrase in libs:
            if f"{lib} {ver}" not in line:
                out.append(f"section 3's line for {wheel} does not name {lib} {ver}")
            if fname not in line:
                out.append(f"section 3's line for {wheel} does not name {fname}")
            if fname not in texts:
                out.append(f"third_party/licenses/{fname} is missing")
            elif phrase not in texts[fname]:
                out.append(f"third_party/licenses/{fname} is not the {lib} text (no '{phrase}')")
            row = next((ln for ln in sec14.splitlines() if re.match(rf"^\| {re.escape(lib)}\b", ln)), "")
            cells = [c.strip() for c in row.strip("|").split("|")]
            if len(cells) < 6 or not cells[2].startswith(ver) or fname not in cells[5] or wheel not in cells[1]:
                out.append(f"SOURCES.md section 14 has no row for {lib} {ver} in {wheel} naming {fname}")
    for needle in ("libiconv 1.18", LIBICONV_URL, LIBICONV_SHA, "libiconv-1.18.COPYING.LIB"):
        if needle not in flat:
            out.append(f"NOTICE does not give libiconv's {needle}")
    return out


_licdir = ROOT / "third_party" / "licenses"
TEXTS = {f.name: f.read_text(errors="replace") for f in _licdir.iterdir() if f.is_file() and f.name != "SOURCES.md"}
SOURCES = (_licdir / "SOURCES.md").read_text()
BASE = native_problems(notices_md, notice, SOURCES, TEXTS)
check("the C libraries and OpenSSL: texts, section 3 lines, SOURCES.md rows and the libiconv source in NOTICE", not BASE, BASE[:8])


def _line_of(wheel):
    return next(ln for ln in notices_md.splitlines() if ln.startswith(f"- {wheel} "))


for wheel, wver, libs in NATIVE:
    for lib, ver, fname, phrase in libs:
        line = _line_of(wheel)
        row = next((ln for ln in SOURCES.split("## 14.", 1)[-1].splitlines() if re.match(rf"^\| {re.escape(lib)}\b", ln)), "")
        mutations = (
            (f"{lib} left out of section 3's line", notices_md.replace(line, line.replace(f"{lib} {ver}", "")), notice, SOURCES, TEXTS),
            (f"{fname} left out of section 3's line", notices_md.replace(line, line.replace(fname, "")), notice, SOURCES, TEXTS),
            (f"{fname} deleted", notices_md, notice, SOURCES, {k: v for k, v in TEXTS.items() if k != fname}),
            (f"{fname} replaced by another text", notices_md, notice, SOURCES, {**TEXTS, fname: "something else"}),
            (f"the SOURCES.md row of {lib} deleted", notices_md, notice, SOURCES.replace(row, ""), TEXTS),
            (f"{lib} at another version in SOURCES.md", notices_md, notice, SOURCES.replace(row, row.replace(f"| {ver}", "| 0.0.1", 1)), TEXTS),
        )
        for label, md, nt, src, tx in mutations:
            if BASE:
                continue  # the real files already fail above; a mutation of them proves nothing
            got = native_problems(md, nt, src, tx)
            check(f"refused: {label}", bool(got), got)
for label, nt in (("libiconv's source URL left out of NOTICE", notice.replace(LIBICONV_URL, "x")),
                  ("libiconv's sha256 left out of NOTICE", notice.replace(LIBICONV_SHA, "x")),
                  ("libiconv's text file left out of NOTICE", notice.replace("libiconv-1.18.COPYING.LIB", "x"))):
    if BASE:
        continue
    got = native_problems(notices_md, nt, SOURCES, TEXTS)
    check(f"refused: {label}", any("libiconv" in g for g in got), got)

# ── section 3's versions against the image (scripts/check_notices_wheel_versions.py) ──
# The smoke test runs that script inside the built image, where the installed
# versions are read. This is its file half: it parses the real section 3, and
# on made-up "installed" sets proves the check names a wrong version and passes
# a right one.
import subprocess  # noqa: E402
import tempfile  # noqa: E402

import check_notices_wheel_versions as nv  # noqa: E402

sec3 = re.search(r"^### 3\. .*?(?=^### 4\. )", notices_md, re.M | re.S).group(0)
bullets = [ln for ln in sec3.splitlines() if ln.startswith("- ")]
NOT_PACKAGES = ("- age (FiloSottile/age) binary", "- Inter font (", "- tree-sitter grammars (")
unread = [ln[:60] for ln in bullets if not nv.ENTRY.match(ln) and not ln.startswith(NOT_PACKAGES)]
check("section 3: every bullet is a package the image check reads, or one of the three that are not packages",
      not unread, unread)
heading = re.search(r"^### 3\. .*\((\d+)\)$", sec3, re.M)
check("section 3: its heading counts its bullets", heading and int(heading.group(1)) == len(bullets),
      (heading and heading.group(1), len(bullets)))
ENTRIES = nv.section3(notices_md)
CPY = next((v for n, v, _l in ENTRIES if nv.canon(n) == "cpython"), None)
HAVE = {nv.canon(n): v for n, v, _l in ENTRIES}
check("image check: section 3 names the Python and the packages it must", CPY and set(nv.REQUIRED) <= set(HAVE),
      sorted(set(nv.REQUIRED) - set(HAVE)))
check("image check: an image at exactly section 3's versions passes", nv.problems(ENTRIES, HAVE, CPY) == [],
      nv.problems(ENTRIES, HAVE, CPY)[:4])
_crated = {nv.canon(re.sub(r"-\d.*$", "", f.name)) for f in files}
check("every wheel with a crates file is one the image check requires section 3 to name", _crated <= set(nv.REQUIRED),
      sorted(_crated - set(nv.REQUIRED)))
for pkg in nv.REQUIRED:
    line = next(e for e in ENTRIES if nv.canon(e[0]) == pkg)
    # Section 3 is right and the image moved on (a build that took the newest release).
    got = nv.problems(ENTRIES, {**HAVE, pkg: line[1] + ".1"}, CPY)
    check(f"image check refuses {pkg} at another version, naming it and both versions",
          len(got) == 1 and line[0] in got[0] and f"says {line[1]}," in got[0] and f"has {line[1]}.1" in got[0], got)
    # The notices are wrong and the image is right (the other way round).
    old = notices_md.replace(f"\n- {line[0]} {line[1]}: ", f"\n- {line[0]} 0.0.1: ", 1)
    got = nv.problems(nv.section3(old), HAVE, CPY)
    check(f"image check refuses section 3 naming {pkg} at 0.0.1, the image having {line[1]}",
          len(got) == 1 and "says 0.0.1," in got[0] and f"has {line[1]}" in got[0], got)
    got = nv.problems(nv.section3(notices_md.replace(f"\n- {line[0]} {line[1]}: ", "\n- ", 1)), HAVE, CPY)
    check(f"image check refuses section 3 with no entry for {pkg}", any("no entry for " + pkg in g for g in got), got)
    got = nv.problems(ENTRIES, {k: v for k, v in HAVE.items() if k != pkg}, CPY)
    check(f"image check refuses {pkg} listed and not in the image", len(got) == 1 and "no such package" in got[0], got)
got = nv.problems(ENTRIES, HAVE, "3.0.0")
check("image check refuses another Python", len(got) == 1 and f"says {CPY}," in got[0] and "has 3.0.0" in got[0], got)
check("image check: a site-packages given by --path leaves the interpreter's own version out",
      nv.problems(ENTRIES, HAVE, None) == [])
# The script itself, as the smoke test runs it, on a made-up site-packages.
with tempfile.TemporaryDirectory() as tmp:
    site = Path(tmp) / "site"
    site.mkdir()
    for n, v, _l in ENTRIES:
        if nv.canon(n) != "cpython":
            d = site / f"{n}-{v}.dist-info"
            d.mkdir()
            (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {n}\nVersion: {v}\n")
    good = Path(tmp) / "good.md"
    good.write_text(notices_md)
    run = [sys.executable, "-I", str(ROOT / "scripts" / "check_notices_wheel_versions.py")]
    r = subprocess.run([*run, str(good), "--path", str(site)], capture_output=True, text=True)
    check("image check, as run: passes on notices that match what is installed", r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr)
    jline = next(e for e in ENTRIES if nv.canon(e[0]) == "jiter")
    bad = Path(tmp) / "bad.md"
    bad.write_text(notices_md.replace(f"\n- jiter {jline[1]}: ", "\n- jiter 0.0.1: ", 1))
    r = subprocess.run([*run, str(bad), "--path", str(site)], capture_output=True, text=True)
    check("image check, as run: exits 1 and names jiter and both versions on a notices file with the wrong one",
          r.returncode == 1 and f"jiter: {bad} (line {jline[2]}) says 0.0.1, the image has {jline[1]}" in r.stdout, r.stdout + r.stderr)
    r = subprocess.run([*run, str(Path(tmp) / "none.md"), "--path", str(site)], capture_output=True, text=True)
    check("image check, as run: exits 1 on a notices file it cannot read", r.returncode == 1, r.stdout + r.stderr)

if FAILED:
    print(f"\n{len(FAILED)} FAILED")
    sys.exit(1)
print(f"\nPASS compiled_crate_notices ({len(files)} crate files, {sum(len(l) for _w, _v, l in NATIVE)} C libraries)")
