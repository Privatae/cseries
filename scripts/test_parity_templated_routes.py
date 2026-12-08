#!/usr/bin/env python3
"""The host-parity ledger counts a route as covered only when kernel_op lets
a call through to it.

The ledger (scripts/generate_capabilities.py) classed a route covered when
its path sat under one of kernel_ops._EXPOSED_PREFIXES. kernel_op itself
(kernel_ops.exposed_route) matches exact contract paths, so a route whose
path takes an id (GET /api/groups/{group_id}) was counted covered while no
call with a real id could reach it: 19 such routes, and the covered count
overstated the Host's reach. The ledger also checked walls by exact path,
while kernel_op walls a concrete path under a templated wall entry too.

Now both read one answer, kernel_ops.exposure(method, path):

  1. exposure says 'template' for an id-taking route under an exposed
     prefix, and exposed_route refuses it (the template itself names nothing
     real, and a real id never matches);
  2. the ledger's route_class follows exposure: such a route is unreachable
     (a gap the ratchet counts), a concrete one is covered, a concrete path
     under a templated wall is walled, a platform-domain scope is walled;
  3. an area the Host reaches in part is labelled partial, never
     unreachable, and its card says how many of its routes the Host cannot
     call instead of telling it the whole area is out of reach.

No DB, no network: the kernel_ops tables and the generator's functions,
imported from the tree.
"""
import os
import re
import sys

ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "brain"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

FAILS: list[str] = []


def check(name: str, ok: bool, detail=None) -> None:
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)
        if detail is not None:
            print(f"     {detail!r}"[:600])


def main() -> int:
    from mastercode.runtime import kernel_ops as ko
    import generate_capabilities as gen

    groups = "/api/groups"
    check("/api/groups is an exposed kernel_op prefix (the fixture this gate leans on)",
          groups in ko._EXPOSED_PREFIXES)
    one = "/api/groups/{group_id}"

    # 1. kernel_op's own answer
    exposure = getattr(ko, "exposure", None)
    check("1. kernel_ops.exposure exists (the one answer kernel_op and the ledger share)",
          callable(exposure))
    if callable(exposure):
        check("1. an id-taking route under an exposed prefix is 'template'",
              exposure("GET", one) == "template", exposure("GET", one))
        check("1. a concrete route under it is 'exposed'", exposure("GET", groups) == "exposed")
        check("1. a path under no exposed prefix is 'outside'",
              exposure("GET", "/api/no-such-area/x") == "outside")
    saved = ko._contract_cache
    ko._contract_cache = {("GET", one): {"method": "GET", "path": one, "scope": "read:group"},
                          ("GET", groups): {"method": "GET", "path": groups, "scope": "read:group"}}
    try:
        check("1. exposed_route refuses the template itself",
              ko.exposed_route("GET", one) is None)
        check("1. ...and a real id, as before", ko.exposed_route("GET", "/api/groups/42") is None)
        check("1. ...and lets the concrete route through",
              ko.exposed_route("GET", groups) is not None)
    finally:
        ko._contract_cache = saved

    # 2. the ledger's class follows kernel_op
    rc = getattr(gen, "route_class", None)
    check("2. generate_capabilities.route_class is importable", callable(rc))
    if callable(rc):
        check("2. an id-taking route under an exposed prefix is UNREACHABLE, not covered",
              rc("GET", one, "read:group", None, set()) == "unreachable",
              rc("GET", one, "read:group", None, set()))
        check("2. the concrete route beside it stays covered",
              rc("GET", groups, "read:group", None, set()) == "covered")
        check("2. a platform-domain scope under an exposed prefix stays walled",
              rc("GET", one, "read:no_such_scope_bits", None, set()) == "walled")
        check("2. an area declared with a named host tool stays covered",
              rc("GET", "/api/x/{id}", None, ["read"], {"read"}) == "covered")
        tmpl_walls = [w for w in ko._WALLED_PATHS if "{" in w
                      and any(w.startswith(p + "/") for p in ko._EXPOSED_PREFIXES)]
        check("2. some wall entry is a template under an exposed prefix (fixture)", bool(tmpl_walls))
        if tmpl_walls:
            w = sorted(tmpl_walls)[0]
            concrete = re.sub(r"\{[^/]*\}", "7", w)
            check("2. a concrete path under a templated wall entry is walled, as kernel_op walls it",
                  rc("DELETE", concrete, None, None, set()) == "walled"
                  and ko._walled_path_for(concrete) == w, (w, concrete))
        # Every class the ledger gives an exposed route agrees with kernel_op.
        for m, p in (("GET", "/api/groups/{group_id}/ballots"), ("POST", "/api/ships/runs/{run_id}/stop"),
                     ("GET", "/api/appearance/desktop/jobs/{job_id}"), ("GET", "/api/appearance")):
            want = "covered" if ko.exposure(m, p) == "exposed" else "unreachable"
            check(f"2. {m} {p}: the ledger says what kernel_op does ({want})",
                  rc(m, p, None, None, set()) == want, rc(m, p, None, None, set()))

    # 3. the area's label and card
    st = getattr(gen, "area_status", None)
    check("3. generate_capabilities.area_status is importable", callable(st))
    if callable(st):
        check("3. covered beside unreachable routes is partial",
              st({"covered": 7, "unreachable": 15}, 22) == "partial")
        check("3. unreachable with nothing covered is unreachable",
              st({"unreachable": 2, "walled": 1}, 3) == "unreachable")
        check("3. any unreviewed route makes the area unreviewed",
              st({"covered": 3, "unreviewed": 1}, 4) == "unreviewed")
        check("3. all covered is covered; covered beside walled is partial",
              st({"covered": 4}, 4) == "covered" and st({"covered": 3, "walled": 1}, 4) == "partial")
    eps = [{"method": "GET", "path": groups, "scope": "read:group", "does": ""},
           {"method": "GET", "path": one, "scope": "read:group", "does": ""}]
    card = gen._area_card({"prefix": groups, "scopes": ["read:group"],
                           "route_classes": {"covered": 1, "unreachable": 1}},
                          eps, "", ["kernel_op"], "partial", [("GET", groups)])
    text = " ".join(card["gotchas"])
    check("3. a partly reached area's card never says the host cannot call the area",
          "cannot call this area directly" not in text, text)
    check("3. ...it says how many of its routes the host cannot call, and why",
          "1 of these routes the host cannot call today" in text and "exact paths" in text, text)
    check("3. ...and still shows the kernel_op call that works",
          'kernel_op({"method": "GET", "path": "/api/groups"})' in card["how"], card["how"][:200])

    if FAILS:
        print(f"\n{len(FAILS)} FAIL")
        return 1
    print("\nall pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
