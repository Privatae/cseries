"""Which crates a Rust library is built from, for a wheel with no SBOM.

A maturin wheel carries a CycloneDX SBOM; a setuptools-rust wheel (tiktoken)
and one built by hand (fastuuid) do not. This works out the list the way Cargo
does, from the crate's Cargo.toml, the crates.io index (each release's
dependencies and features) and either the Cargo.lock that ships in the sdist or,
when none ships, the newest release of each crate published before the wheel
was uploaded. The result is the crates compiled in on Linux: normal
dependencies only (build and dev dependencies are left out), the ones whose
target condition holds on x86_64 or aarch64 Linux, and the optional ones the
requested features switch on. scripts/crate_notices.py uses it; it is no gate.

Pure functions: the index comes in as a callable, so the tests run offline.
"""
import re
import tomllib

TRIPLES = ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu")
LINUX = tuple({"target_os": "linux", "target_family": "unix", "target_arch": arch, "target_env": "gnu",
               "target_vendor": "unknown", "target_pointer_width": "64", "target_endian": "little"}
              for arch in ("x86_64", "aarch64"))


# ── cfg(...) ──────────────────────────────────────────────────────────────
def cfg_eval(expr: str, t: dict) -> bool:
    """A cfg expression on the target t. A key the target does not define
    (target_feature, target_has_atomic) counts as true, so a crate is never
    dropped on a guess; a bare flag that is not `unix` (windows, test,
    debug_assertions, a crate's own --cfg) is false."""
    toks = re.findall(r'[A-Za-z_][A-Za-z0-9_]*|"[^"]*"|[(),=]', expr)
    pos = [0]

    def term() -> bool:
        name = toks[pos[0]]
        pos[0] += 1
        if pos[0] < len(toks) and toks[pos[0]] == "(":
            pos[0] += 1
            args = []
            while toks[pos[0]] != ")":
                args.append(term())
                if toks[pos[0]] == ",":
                    pos[0] += 1
            pos[0] += 1
            if name == "all":
                return all(args)
            if name == "any":
                return any(args)
            if name == "not":
                return not args[0]
            raise ValueError(f"cfg: unknown function {name}")
        if pos[0] < len(toks) and toks[pos[0]] == "=":
            val = toks[pos[0] + 1].strip('"')
            pos[0] += 2
            if name in t:
                return t[name] == val
            return name != "feature"
        return name == "unix"

    out = term()
    if pos[0] != len(toks):
        raise ValueError(f"cfg: trailing text in {expr!r}")
    return out


def target_ok(spec) -> bool:
    """A dependency's `target` field: absent, a triple, or cfg(...)."""
    if not spec:
        return True
    if spec.startswith("cfg("):
        return any(cfg_eval(spec[4:-1], t) for t in LINUX)
    return spec in TRIPLES


# ── versions and requirements ─────────────────────────────────────────────
def vparse(s: str):
    core, _, pre = s.split("+")[0].partition("-")
    n = [int(x) for x in core.split(".")]
    return tuple((n + [0, 0, 0])[:3]), pre


def vkey(s: str):
    v, pre = vparse(s)
    return v, (1, "") if not pre else (0, pre)


def group(s: str):
    """The semver-compatible group Cargo keeps one release of."""
    (a, b, c), _ = vparse(s)
    return (a,) if a else (0, b) if b else (0, 0, c)


_COMP = re.compile(r"^(\^|~|=|>=|<=|>|<)?\s*(\d+|[*xX])(?:\.(\d+|[*xX]))?(?:\.(\d+|[*xX]))?(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$")


def req_matches(req: str, ver: str) -> bool:
    v, vpre = vparse(ver)
    for part in req.split(","):
        m = _COMP.match(part.strip())
        if not m:
            raise ValueError(f"requirement {req!r}: cannot read {part!r}")
        op, a, b, c, pre = m.groups()
        op = op or "^"
        if a in ("*", "x", "X"):
            continue
        a = int(a)
        b = None if b in (None, "*", "x", "X") else int(b)
        c = None if c in (None, "*", "x", "X") else int(c)
        if vpre and not pre:
            return False
        lo = (a, b or 0, c or 0)
        if op == "=":
            ok = v[0] == a and (b is None or v[1] == b) and (c is None or v[2] == c)
        elif op == ">=":
            ok = v >= lo
        elif op == ">":
            ok = v > lo if c is not None else v >= ((a, b + 1, 0) if b is not None else (a + 1, 0, 0))
        elif op == "<":
            ok = v < lo
        elif op == "<=":
            ok = v <= lo if c is not None else v < ((a, b + 1, 0) if b is not None else (a + 1, 0, 0))
        elif op == "~":
            ok = lo <= v < ((a + 1, 0, 0) if b is None else (a, b + 1, 0))
        else:  # ^
            hi = (a + 1, 0, 0) if a else (1, 0, 0) if b is None else (0, b + 1, 0) if b else (0, 1, 0) if c is None else (0, 0, c + 1)
            ok = lo <= v < hi
        if not ok:
            return False
    return True


# ── Cargo.toml as an index row ────────────────────────────────────────────
def manifest_row(toml_text: str) -> dict:
    """The crate's own Cargo.toml, in the shape of a crates.io index row."""
    t = tomllib.loads(toml_text)
    deps = []

    def add(table: dict, kind: str, target):
        for local, spec in (table or {}).items():
            if isinstance(spec, str):
                spec = {"version": spec}
            if spec.get("workspace"):
                raise ValueError(f"{local}: a workspace dependency; read the crate's index row instead")
            deps.append({"name": local, "package": spec.get("package"), "req": spec.get("version", "*"),
                         "features": list(spec.get("features", [])), "optional": bool(spec.get("optional")),
                         "default_features": spec.get("default-features", spec.get("default_features", True)),
                         "target": target, "kind": kind})

    add(t.get("dependencies"), "normal", None)
    add(t.get("build-dependencies"), "build", None)
    add(t.get("dev-dependencies"), "dev", None)
    for spec, tt in (t.get("target") or {}).items():
        add(tt.get("dependencies"), "normal", spec)
        add(tt.get("build-dependencies"), "build", spec)
        add(tt.get("dev-dependencies"), "dev", spec)
    return {"name": t["package"]["name"], "vers": t["package"]["version"], "deps": deps,
            "features": {k: list(v) for k, v in (t.get("features") or {}).items()}}


# ── the walk ──────────────────────────────────────────────────────────────
def walk(root_key, root_row: dict, features, pick, rows):
    """The crates compiled in when root is built with `features` (default
    features on). pick(parent_key, crate, req) names the version of `crate`
    that satisfies req; rows(crate) is the crate's index rows by version.
    Returns {(crate, version): enabled features} without the root."""
    st = {}
    ask = {}

    def row(key):
        return root_row if key == root_key else rows(key[0])[key[1]]

    def fmap(key):
        r = row(key)
        out = {k: list(v) for k, v in (r.get("features") or {}).items()}
        out.update({k: list(v) for k, v in (r.get("features2") or {}).items()})
        return out

    def request(key, feats, default):
        s = st.setdefault(key, {"feat": set(), "opt": set(), "default": False})
        fm = fmap(key)
        before = (len(s["feat"]), len(s["opt"]), s["default"])
        todo = list(feats)
        if default and not s["default"]:
            s["default"] = True
            todo.append("default")
        while todo:
            f = todo.pop()
            if f in s["feat"]:
                continue
            s["feat"].add(f)
            for e in fm.get(f, []):
                if e.startswith("dep:"):
                    s["opt"].add(e[4:])
                elif "/" in e:
                    dep, _, sub = e.partition("/")
                    if not dep.endswith("?"):
                        s["opt"].add(dep)
                    ask.setdefault((key, dep.rstrip("?")), set()).add(sub)
                else:
                    todo.append(e)
            if f not in fm and any(d["name"] == f and d["optional"] for d in row(key)["deps"]):
                s["opt"].add(f)  # an optional dependency is a feature of its own name
        return before != (len(s["feat"]), len(s["opt"]), s["default"])

    request(root_key, features, True)
    changed = True
    while changed:
        changed = False
        for key in list(st):
            s = st[key]
            for d in row(key)["deps"]:
                if d.get("kind", "normal") != "normal" or not target_ok(d.get("target")):
                    continue
                local = d["name"]
                if d["optional"] and local not in s["opt"]:
                    continue
                pkg = d.get("package") or local
                child = (pkg, pick(key, pkg, d["req"]))
                n_ask = len(ask.get((key, local), ()))
                if request(child, list(d["features"]) + sorted(ask.get((key, local), ())), d["default_features"]):
                    changed = True
                if n_ask != len(ask.get((key, local), ())):
                    changed = True
    return {k: sorted(v["feat"]) for k, v in st.items() if k != root_key}


# ── picking versions ──────────────────────────────────────────────────────
def lock_pick(lock: dict):
    """Versions from a parsed Cargo.lock: the one version of the crate that
    satisfies the requirement, or the one the parent's lock entry lists."""
    by_name = {}
    for p in lock["package"]:
        by_name.setdefault(p["name"], {})[p["version"]] = p

    def pick(parent, crate, req):
        have = by_name.get(crate, {})
        cands = [v for v in have if req_matches(req, v)]
        if len(cands) > 1:
            listed = [x.split(" ")[1] for x in by_name.get(parent[0], {}).get(parent[1], {}).get("dependencies", [])
                      if x.startswith(crate + " ")]
            cands = [v for v in cands if v in listed] or cands
        if not cands:
            raise SystemExit(f"{parent[0]} {parent[1]} needs {crate} {req}; Cargo.lock has "
                             f"{', '.join(have) or 'no such crate'}")
        return max(cands, key=vkey)
    return pick, by_name


def newest_pick(rows, cutoff: str, seen: dict):
    """Versions as Cargo takes them with no lock: for each semver-compatible
    group of a crate, the newest release published at or before `cutoff` that
    satisfies every requirement put on that group; `seen` keeps the
    requirements across passes, so a later pass sees them from the start."""
    def pick(parent, crate, req):
        ok = [v for v, r in rows(crate).items() if not r.get("yanked") and r.get("pubtime", "") <= cutoff]
        first = [v for v in ok if req_matches(req, v)]
        if not first:
            raise SystemExit(f"{parent[0]} {parent[1]} needs {crate} {req}: no release published by {cutoff} satisfies it")
        g = group(max(first, key=vkey))
        reqs = seen.setdefault((crate, g), set())
        reqs.add(req)
        both = [v for v in ok if group(v) == g and all(req_matches(r, v) for r in reqs)]
        if not both:
            raise SystemExit(f"{crate}: no release satisfies {sorted(reqs)}")
        return max(both, key=vkey)
    return pick


def resolve_newest(root_key, root_row, features, rows, cutoff: str):
    """walk() with newest_pick, repeated until the set of crates settles."""
    prev, seen = None, {}
    for _ in range(6):
        pick = newest_pick(rows, cutoff, seen)
        got = walk(root_key, root_row, features, pick, rows)
        if set(got) == prev:
            return got
        prev = set(got)
    raise SystemExit("the crate list did not settle")
