#!/usr/bin/env python3
"""Write the licence file for the Rust crates a Python wheel compiles in.

A maturin-built wheel carries a CycloneDX SBOM of the crates its native module
was built from (<name>-<version>.dist-info/sboms/*.cyclonedx.json). THIRD-PARTY-
NOTICES.md names the wheel under its own licence; this lists what the wheel
compiles in and carries each crate's licence texts, so a recipient gets the
notices those licences ask for. Run it when a wheel's version changes:

    python3 scripts/crate_notices.py --name tree-sitter-language-pack --version 1.29.0 \\
        --wheel-tags "cp311-abi3 manylinux_2_34, x86_64 and aarch64" \\
        --sbom x86_64.json --sbom aarch64.json \\
        --out third_party/licenses/tree-sitter-language-pack-1.29.0-crates.txt

Every crate archive is fetched from static.crates.io and must match the sha256
the crates.io index records for that version (the digest Cargo checks against
Cargo.lock); a crate that does not match stops the run. The texts are every
LICENSE, LICENCE, COPYING, COPYRIGHT, NOTICE, PATENTS, AUTHORS and UNLICENSE
file at the top of the archive; texts that are the same apart from line
endings and trailing spaces are given once. A crate whose archive carries no
such file is listed in the output under its own heading, to be filled from its
repository by hand (the run prints it).

The SBOM marks build-only crates "excluded": they are not compiled into the
module and are left out. Crates built from the wheel's own source (a path, not
the registry) are covered by the wheel's own licence and are named, not
fetched. `--check FILE` re-reads FILE and the SBOMs and exits 1 when the crate
list in FILE is not the list the SBOMs give (what test_compiled_crate_notices
does with the committed files).

A wheel with no SBOM (a setuptools-rust build, or one made by hand) is read
from the crate's Cargo.toml instead (scripts/crate_closure.py works out which
crates Cargo builds in on Linux: normal dependencies, the target conditions
that hold on x86_64 and aarch64 Linux, the optional ones the features switch
on). With the sdist's Cargo.lock the versions are the lock's:

    python3 scripts/crate_notices.py --name fastuuid --version 0.14.0 \\
        --wheel-tags "cp314 manylinux_2_17, x86_64 and aarch64" \\
        --manifest Cargo.toml --cargo-lock Cargo.lock --so x86_64.so --so aarch64.so \\
        --out third_party/licenses/fastuuid-0.14.0-crates.txt

With no lock anywhere (tiktoken) the versions are the newest release of each
crate published before the wheel was uploaded, which is what Cargo takes with
no lock (--resolve-at is the upload time; --features the sdist's setup.py asks
for). Every binary given with --so is read for the crates it names in its
panic and assert paths (registry/src/.../<name>-<version>/): a name and version
there that the list does not have stops the run, and the crates it names are
the evidence the run reports for the versions it did not read from a lock.

This is a tool, not a gate, and it needs the network.
"""
import argparse
import concurrent.futures
import hashlib
import io
import json
import re
import sys
import tarfile
import textwrap
import tomllib
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crate_closure  # noqa: E402

LICENCE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|COPYRIGHT|NOTICE|PATENTS|AUTHORS|UNLICENSE)([-_. ].*)?$", re.I)
CRATE_URL = "https://static.crates.io/crates/{n}/{n}-{v}.crate"
UA = {"User-Agent": "cseries-notices-tool"}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read()


def index_path(name: str) -> str:
    n = name.lower()
    if len(n) <= 2:
        return f"{len(n)}/{n}"
    if len(n) == 3:
        return f"3/{n[0]}/{n}"
    return f"{n[:2]}/{n[2:4]}/{n}"


_INDEX: dict[str, dict[str, dict]] = {}


def index_rows(name: str) -> dict[str, dict]:
    """version -> the crates.io sparse index row (cksum, deps, features,
    pubtime), read once per crate."""
    if name not in _INDEX:
        out = {}
        for line in _get(f"https://index.crates.io/{index_path(name)}").decode().splitlines():
            if line.strip():
                row = json.loads(line)
                out[row["vers"]] = row
        _INDEX[name] = out
    return _INDEX[name]


def index_checksums(name: str) -> dict[str, str]:
    """version -> sha256, from the crates.io sparse index."""
    return {v: r["cksum"] for v, r in index_rows(name).items()}


def sbom_crates(path: Path):
    """(registry crates, path crates, excluded count): registry crates as
    {(name, version): spdx}, path crates as {(name, version): spdx}."""
    d = json.loads(Path(path).read_text())
    reg, local, excluded = {}, {}, 0
    for c in d["components"]:
        if c.get("scope") == "excluded":
            excluded += 1
            continue
        lic = c.get("licenses") or [{}]
        spdx = lic[0].get("expression") or (lic[0].get("license") or {}).get("id") or "NOASSERTION"
        key = (c["name"], c["version"])
        (local if c["bom-ref"].startswith("path+") else reg)[key] = spdx
    return reg, local, excluded


def merged_sboms(paths):
    """(registry crates, path crates, excluded count, {crate: [labels of the
    SBOMs that list it]} for the crates not in every SBOM): the union over the
    architectures. A crate only some architectures compile (cpufeatures on x86)
    is still in the list."""
    each = [(Path(p).name.rsplit(".", 2)[-2] if Path(p).name.count(".") >= 2 else Path(p).name, sbom_crates(p))
            for p in paths]
    reg, local, excluded = {}, {}, 0
    for _label, (r, loc, ex) in each:
        reg.update(r)
        local.update(loc)
        excluded = max(excluded, ex)
    partial = {k: [lb for lb, (r, _l, _e) in each if k in r] for k in reg
               if any(k not in r for _lb, (r, _l, _e) in each)}
    return reg, local, excluded, partial


SO_PATH = re.compile(rb"registry/src/[^/\x00]+/([A-Za-z0-9_.+-]+?)-(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?)/")


def binary_crates(paths) -> dict[tuple[str, str], int]:
    """The (crate, version) pairs a compiled Rust module names in its panic and
    assert paths, with how often: the binary's own record of what it was built
    from. A crate whose code never panics leaves none."""
    out: dict[tuple[str, str], int] = {}
    for p in paths:
        for m in SO_PATH.finditer(Path(p).read_bytes()):
            k = (m.group(1).decode(), m.group(2).decode())
            out[k] = out.get(k, 0) + 1
    return out


def cargo_crates(args):
    """(crates.io crates as {(name, version): ""}, name and version of the
    wheel's own crate, crates in the lock that are not compiled in on Linux or
    None, the binaries' named crates) from Cargo.toml and, when there is one,
    Cargo.lock. Stops when a binary names a crate the list lacks."""
    root = crate_closure.manifest_row(Path(args.manifest).read_text())
    key = (root["name"], root["vers"])
    feats = [f for f in (args.features or "").split(",") if f]
    if args.cargo_lock:
        lock = tomllib.loads(Path(args.cargo_lock).read_text())
        pick, by_name = crate_closure.lock_pick(lock)
        got = crate_closure.walk(key, root, feats, pick, index_rows)
        for n, v in got:
            if by_name[n][v].get("checksum") != index_rows(n)[v]["cksum"]:
                raise SystemExit(f"{n} {v}: the lock's checksum is not the index's")
        out = sorted((p["name"], p["version"]) for p in lock["package"] if (p["name"], p["version"]) not in got and (p["name"], p["version"]) != key)
    else:
        got = crate_closure.resolve_newest(key, root, feats, index_rows, args.resolve_at)
        out = None
    named = binary_crates(args.so)
    wrong = sorted(set(named) - set(got))
    if wrong:
        raise SystemExit("the binaries name crates the list does not have: " + ", ".join(f"{n} {v}" for n, v in wrong))
    return {k: "" for k in got}, key, out, named


def norm(text: str) -> str:
    return "\n".join(ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip("\n") + "\n"


VCS_CANDIDATES = ("LICENSE", "LICENSE-MIT", "LICENSE-APACHE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING")


def repository_files(data: bytes) -> dict[str, str]:
    """For an archive with no licence file: the candidates found in the
    repository at the commit it was packaged from (.cargo_vcs_info.json), in
    the crate's own directory first, then at the root. GitHub only."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        try:
            info = json.loads(next(t.extractfile(m).read() for m in t.getmembers() if m.name.endswith("/.cargo_vcs_info.json")))
            toml = next(t.extractfile(m).read().decode() for m in t.getmembers() if m.name.count("/") == 1 and m.name.endswith("/Cargo.toml"))
        except StopIteration:
            return {}
    m = re.search(r'^repository\s*=\s*"https://github\.com/([^"/]+/[^"/]+?)(?:\.git)?/?"', toml, re.M)
    if not m:
        return {}
    sha, sub = info["git"]["sha1"], info.get("path_in_vcs", "").strip("/")
    found = {}
    for fname in VCS_CANDIDATES:
        for path in ([f"{sub}/{fname}"] if sub else []) + [fname]:
            try:
                text = _get(f"https://raw.githubusercontent.com/{m.group(1)}/{sha}/{path}").decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 — a 404 is the answer
                continue
            found[f"{fname} (repository file at {sha[:12]})"] = text
            break
    return found


def fetch_crate(name: str, version: str, cache: Path) -> tuple[dict[str, str], str, str, bool]:
    """({file name: text}, sha256, SPDX expression of its Cargo.toml, whether
    it is a procedural-macro crate) from the archive; stops on a digest that is
    not the index's."""
    want = index_checksums(name).get(version)
    if not want:
        raise SystemExit(f"{name} {version}: not in the crates.io index")
    cached = cache / f"{name}-{version}.crate"
    data = cached.read_bytes() if cached.exists() else _get(CRATE_URL.format(n=name, v=version))
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise SystemExit(f"{name} {version}: sha256 {got} is not the index's {want}")
    cache.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    files, spdx, proc = {}, "NOASSERTION", False
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in t.getmembers():
            parts = m.name.split("/")
            if m.isfile() and len(parts) == 2 and LICENCE_FILE.match(parts[1]):
                files[parts[1]] = t.extractfile(m).read().decode("utf-8", "replace")
            if m.isfile() and len(parts) == 2 and parts[1] == "Cargo.toml":
                toml = tomllib.loads(t.extractfile(m).read().decode("utf-8", "replace"))
                spdx = toml.get("package", {}).get("license") or spdx
                proc = bool((toml.get("lib") or {}).get("proc-macro") or (toml.get("lib") or {}).get("proc_macro"))
    return files or repository_files(data), got, spdx, proc


def intro(args, reg, local, excluded, partial, cargo, proc, names) -> str:
    """The first paragraph of the file: where the list comes from."""
    if cargo is None:
        return (
            f"The {args.name} {args.version} wheels ({args.wheel_tags}) carry a CycloneDX SBOM, "
            f"{args.sbom_path}, which lists the crates the wheel's native module was built from. "
            f"It lists {len(reg) + len(local)} crates as required: {len(local)} built from the wheel's own source "
            f"({names(local)}; covered by the wheel's own licence) and the {len(reg)} crates.io crates below. "
            f"It lists {excluded} more as build tools only; they are not here."
            + (" The SBOMs of the architectures list the same crates."
               if len(args.sbom) > 1 and not partial else
               " The crates are the union of the architectures' SBOMs; " + ", ".join(
                   f"{n} {v} is in the {' and '.join(lbs)} SBOM only" for (n, v), lbs in sorted(partial.items())) + "."
               if partial else ""))
    key, not_built, named = cargo
    read = ("Read the way Cargo reads them for Linux (x86_64 and aarch64: normal dependencies, the target "
            f"conditions that hold there, the optional crates the features switch on"
            + (f", the `{args.features}` feature" if args.features else "") + ")")
    unread = sorted(set(reg) - set(named))
    if args.cargo_lock:
        text = (f"The {args.name} {args.version} sdist carries Cargo.toml and Cargo.lock, which pin the crates the "
                f"wheel's native module is built from; the wheel itself carries no SBOM. {read}, the lock gives the "
                f"{len(reg)} crates.io crates below as compiled in; the lock's other {len(not_built)} crates are for "
                f"other targets or are used only while building and are not here ({names(not_built)}). The wheel's own "
                f"binaries name {len(named)} crates in their panic and assert paths ({names(named)}), at the versions "
                f"in the lock.")
    else:
        text = (f"The {args.name} {args.version} sdist and its repository carry no Cargo.lock and the wheel carries no "
                f"SBOM, so the versions the wheel was built with are not recorded. {read}, each crate taken at its newest "
                f"release published before the wheel was uploaded ({args.resolve_at}), which is what Cargo takes with no "
                f"lock, gives the {len(reg)} crates.io crates below. The wheel's own binaries name {len(named)} of them "
                f"with their versions in their panic and assert paths ({names(named)}); that rule gives every one of those "
                f"versions. For the other {len(unread)} ({names(unread)}) the wheel records no version: the "
                f"version listed is the rule's, not read from the wheel.")
    if proc:
        text += (f" Procedural-macro crates ({names(proc)}) run in the compiler and are not in the binary, and "
                 "neither are the crates only they use; their texts are carried anyway.")
    return text + f" The wheel's own crate, {key[0]} {key[1]}, is covered by the wheel's own licence."


def build(args) -> str:
    cargo = None
    if args.manifest:
        reg, key, not_built, named = cargo_crates(args)
        local, excluded, partial, cargo = {}, 0, {}, (key, not_built, named)
    else:
        reg, local, excluded, partial = merged_sboms(args.sbom)
    cache = Path(args.cache)
    got: dict[tuple[str, str], dict[str, str]] = {}
    lic, proc = {}, []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(fetch_crate, n, v, cache): (n, v) for (n, v) in reg}
        for f in concurrent.futures.as_completed(futs):
            got[futs[f]] = f.result()[0]
            lic[futs[f]] = f.result()[2]
            if f.result()[3]:
                proc.append(futs[f])
    if cargo is not None:
        reg = {k: lic[k] for k in reg}
    crates = sorted(reg, key=lambda k: (k[0].lower(), k[1]))
    # Group the texts: normalised text -> [(crate, file)].
    groups: dict[str, list[tuple[str, str, str]]] = {}
    bare = []
    for n, v in crates:
        if not got[(n, v)]:
            bare.append((n, v))
        for fname, text in sorted(got[(n, v)].items()):
            groups.setdefault(norm(text), []).append((n, v, fname))
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[1][0][0].lower(), kv[1][0][2]))
    number = {text: i for i, (text, _) in enumerate(ordered, 1)}
    refs = {k: [] for k in crates}
    for text, carriers in ordered:
        for n, v, _f in carriers:
            if number[text] not in refs[(n, v)]:
                refs[(n, v)].append(number[text])
    mpl = [(n, v) for (n, v), s in reg.items() if re.search(r"(^|[ (])MPL-2\.0($|[ )])", s) and " OR " not in s]
    names = lambda cs: ", ".join(f"{n} {v}" for n, v in sorted(cs))  # noqa: E731
    paras = [
        intro(args, reg, local, excluded, partial, cargo, proc, names),
        "Each crate's archive was fetched from https://static.crates.io/crates/<name>/<name>-<version>.crate "
        "and matched the sha256 the crates.io index records for that version (the digest Cargo checks "
        "against Cargo.lock). The texts are every LICENSE, LICENCE, COPYING, COPYRIGHT, NOTICE, PATENTS, "
        "AUTHORS and UNLICENSE file at the top of each archive. Texts that are the same apart from line "
        "endings and trailing spaces are given once, under the list of crates that carry them. "
        + ("No archive carries a NOTICE file." if not any(f.upper().startswith("NOTICE") for _t, cs in ordered for _n, _v, f in cs)
           else "NOTICE files: " + names({(n, v) for _t, cs in ordered for n, v, f in cs if f.upper().startswith("NOTICE")}) + "."),
    ]
    from_repo = sorted((n, v) for (n, v), fs in got.items() if fs and all("(repository file at" in f for f in fs))
    if from_repo:
        paras.append(f"Archives with no licence file: {names(from_repo)}. Their texts are the files in the crate's "
                     "repository at the commit the archive was packaged from (its .cargo_vcs_info.json), "
                     "named as such below.")
    if bare:
        paras.append(f"Archives with no licence file and none in their repository: {names(bare)} (listed at the end).")
    if mpl:
        paras.append(f"MPL-2.0 only: {names(mpl)}. Their source is the archive at the URL above, for each "
                     "name and version.")
    out = [f"Rust crates compiled into {args.name} {args.version}", "=" * 72]
    for para in paras:
        out += ["", *textwrap.wrap(para, 78, break_long_words=False, break_on_hyphens=False)]
    out += ["", f"Crates ({len(reg)}), with the SPDX expression from "
            + ("the SBOM" if cargo is None else "the crate's own Cargo.toml") + " and their texts", "-" * 72]
    for n, v in crates:
        r = ", ".join(f"[{i}]" for i in refs[(n, v)]) or "(none in the archive)"
        out.append(f"{n} {v}: {reg[(n, v)]}  {r}")
    out += ["", f"Texts ({len(ordered)})", "-" * 72]
    for text, carriers in ordered:
        out += ["", "=" * 72, f"[{number[text]}] carried by {len({(n, v) for n, v, _ in carriers})}:"]
        out += [f"    {n} {v}: {f}" for n, v, f in sorted(carriers, key=lambda c: (c[0].lower(), c[1], c[2]))]
        out += ["=" * 72, "", text.rstrip("\n")]
    if bare:
        out += ["", "=" * 72, "Archives with no licence file", "=" * 72, ""]
        out += [f"{n} {v}: {reg[(n, v)]}" for n, v in bare]
        print("no licence file in the archive for: " + ", ".join(f"{n} {v}" for n, v in bare), file=sys.stderr)
    return "\n".join(out) + "\n"


def listed_crates(text: str) -> dict[tuple[str, str], str]:
    """The (name, version) -> SPDX rows of the Crates section of a file this
    tool wrote."""
    rows, on = {}, False
    for ln in text.splitlines():
        if ln.startswith("Crates ("):
            on = True
            continue
        if on and ln.startswith("Texts ("):
            break
        m = re.match(r"^(\S+) (\S+): (.*?)(?:  (?:\[\d+\](?:, )?)+|  \(none in the archive\))?$", ln) if on else None
        if m and ln.strip() and not ln.startswith("-"):
            rows[(m.group(1), m.group(2))] = m.group(3).strip()
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--name")
    ap.add_argument("--version")
    ap.add_argument("--wheel-tags", default="")
    ap.add_argument("--sbom", action="append", default=[], type=Path)
    ap.add_argument("--manifest", type=Path, help="the wheel's own Cargo.toml (a wheel with no SBOM)")
    ap.add_argument("--cargo-lock", type=Path, help="its Cargo.lock, when the sdist has one")
    ap.add_argument("--features", default="", help="the features the wheel is built with, comma-separated")
    ap.add_argument("--resolve-at", default="", help="with no lock: the wheel's upload time, 2026-08-17T19:48:31Z")
    ap.add_argument("--so", action="append", default=[], type=Path, help="a compiled module of the wheel")
    ap.add_argument("--sbom-path", default="", help="the SBOM's path inside the wheel, as the file names it")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--cache", default="/tmp/crate-notices-cache")
    ap.add_argument("--check", type=Path)
    a = ap.parse_args()
    if bool(a.sbom) == bool(a.manifest):
        ap.error("give --sbom (a wheel with an SBOM) or --manifest (one without)")
    if a.manifest and not (a.cargo_lock or a.resolve_at):
        ap.error("--manifest needs --cargo-lock, or --resolve-at when the sdist has no lock")
    if a.check:
        reg = cargo_crates(a)[0] if a.manifest else merged_sboms(a.sbom)[0]
        have = listed_crates(a.check.read_text())
        if a.manifest:
            have = {k: "" for k in have}
        if have != reg:
            print("differs: " + ", ".join(f"{n} {v}" for n, v in sorted(set(have) ^ set(reg))[:10]))
            sys.exit(1)
        print(f"{a.check.name}: the {len(reg)} crates match what the SBOMs or Cargo give")
        return
    a.out.write_text(build(a))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
