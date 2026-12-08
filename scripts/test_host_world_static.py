#!/usr/bin/env python3
# gate-scope: whole-tree — every .py file under brain/ and server/
"""Gate: the kernel reads the Host's own schema only through its executor.

A view or function the Host wrote runs with the rights of whoever reads it. If
kernel code read `world` as `entity` (the superuser the brain pool connects
as), the Host's code would run as the superuser. So:

  1. No string literal in server/ or brain/ names an object in `world`
     (`world.<name>`), except in brain/mastercode/world_db.py, the executor.
     Catalog reads (`n.nspname = 'world'`) name no object and run no Host code,
     so they are not matched. Every spelling Postgres reads as the schema is
     matched: quoted ("world".t), upper-case (WORLD.t, folded to world), and
     spaces round the dot (world . t). An f-string's {...} parts are read as
     a stand-in name, so f"FROM world.{t}" is seen, and so is
     sql.Identifier("world", ...). A string that only TELLS the Host what to
     send through its own `data` tool (which runs in world_db) is listed in
     TEXT_ONLY with the reason, and an entry that no longer matches fails.
  2. world_db.py takes no pool but the host_world lane: it never calls the
     brain, control or recall pool getters.
  3. The `data` dispatch branch in runtime/tools.py hands world_db no pool.

Container-free: an AST walk of the source.
  python3 scripts/test_host_world_static.py
"""
import ast
import os
import re
import sys
from pathlib import Path
from tools_source import tools_source  # tools.py and the modules split out of it

ROOT = Path(os.environ.get("APP_ROOT") or Path(__file__).resolve().parents[1])
EXECUTOR = ROOT / "brain" / "mastercode" / "world_db.py"
# `routes/world.py` is a file name (cited in descriptions such as
# server/middleware/body_cap.py's caps), not an object in the schema. Only the
# path form is passed over: a bare `world.py` can be a table named `py`.
#
# The schema as Postgres reads it: bare (any case: WORLD folds to world) or
# quoted, then the dot, then a name, a quoted name or an f-string stand-in.
# Spaces before the dot are SQL and never prose; a space only AFTER the dot
# is also prose ("the whole world. Then"), so that form needs a lower-case
# name on the same line.
OBJECT_IN_WORLD = re.compile(
    r"(?<![\w.])(?!(?<=/)world\.py\b)(?:\"world\"|world)"
    r"(?:\.[A-Za-z_\"{]|\s+\.\s*[A-Za-z_\"{]|\.[ \t]+(?-i:[a-z_\"{]))",
    re.I)
# What an f-string's {...} part reads as: a name, so world.{t} is world.<name>.
STAND_IN = "{x}"
# (file, enclosing function) -> why its world.<name> text runs no kernel read.
TEXT_ONLY = {
    ("brain/mastercode/world_recall.py", "open_call"):
        "writes the SQL the Host may send through its own data tool "
        "(operate tool='data' op='sql'), which world_db runs on the host_world lane",
}

failed = 0


def check(label, cond, detail=""):
    global failed
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  <- {detail}"))
    if not cond:
        failed += 1


_names = ["SELECT * FROM world.tbl", 'world."Quoted"', "FROM world.py WHERE", "(world.py)",
          'FROM "world".tbl', 'FROM "world"."Tbl"', "FROM WORLD.tbl", "FROM World.tbl",
          "FROM world . tbl", "FROM world .tbl", "FROM world\n  .tbl", "FROM world. tbl",
          "FROM world.{x}"]
_paths = ["(routes/world.py)", "server/routes/world.py:12", "the whole world. Then it",
          "skills, world. Empty = every store", "the document's world.\n\nNOT CHECKED",
          "networld.tbl", "hello_world.tbl", "n.nspname = 'world'"]
check("1 the pattern names world objects in every spelling and passes over the "
      "routes/world.py path and prose",
      all(OBJECT_IN_WORLD.search(s) for s in _names)
      and not any(OBJECT_IN_WORLD.search(s) for s in _paths),
      str([s for s in _names if not OBJECT_IN_WORLD.search(s)]
          + [s for s in _paths if OBJECT_IN_WORLD.search(s)]))


def literals(tree):
    """Every string constant, with f-strings flattened: each {...} part reads
    as STAND_IN, so f"world.{t}" reads world.{x}, a name. Also the schema
    named by sql.Identifier("world", ...) (psycopg), as `"world".{x}`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str)
                           else STAND_IN for v in node.values)
            yield node.lineno, text
        elif isinstance(node, ast.Call):
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if fn == "Identifier" and len(node.args) > 1 and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                yield node.lineno, f'"{node.args[0].value}".{STAND_IN}'


def functions_at(tree):
    """line -> the name of the innermost function holding it."""
    at = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for ln in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                if ln not in at or at[ln][0] < node.lineno:
                    at[ln] = (node.lineno, node.name)
    return {ln: name for ln, (_, name) in at.items()}


def world_hits(tree, rel):
    """(line, why-allowed or None) for every literal naming a world object."""
    fns = None
    for line, text in literals(tree):
        if OBJECT_IN_WORLD.search(text):
            fns = fns if fns is not None else functions_at(tree)
            yield line, TEXT_ONLY.get((rel, fns.get(line)))


_probe = ast.parse('def f(t, sql):\n'
                   '    a = f"SELECT * FROM world.{t}"\n'
                   '    b = sql.Identifier("world", t)\n'
                   '    c = f"SELECT * FROM {t}.x"\n')
check("1 an f-string's {...} part and sql.Identifier('world', ...) are seen",
      sorted(ln for ln, _ in world_hits(_probe, "probe.py")) == [2, 3],
      str(list(world_hits(_probe, "probe.py"))))

hits, allowed_used = [], set()
for base in ("server", "brain"):
    for path in sorted((ROOT / base).rglob("*.py")):
        if path == EXECUTOR or "__pycache__" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        rel = path.relative_to(ROOT).as_posix()
        fns = None
        for line, why in world_hits(tree, rel):
            if why:
                fns = fns if fns is not None else functions_at(tree)
                allowed_used.add((rel, fns.get(line)))
            else:
                hits.append(f"{rel}:{line}")
check("1 no kernel string names an object in `world` outside world_db.py", not hits, str(hits[:10]))
check("1 every TEXT_ONLY entry still holds a world.<name> text (no stale pass)",
      set(TEXT_ONLY) <= allowed_used, str(sorted(set(TEXT_ONLY) - allowed_used)))

src = EXECUTOR.read_text(encoding="utf-8")
other_lanes = [g for g in ("get_pool(", "get_control_pool(", "get_recall_pool(", "_pool =", "brain_service._pool")
               if g in src]
check("2 world_db.py reaches no pool but host_world's", not other_lanes, str(other_lanes))
check("2 and it does use the host_world lane",
      "get_world_pool()" in src and "world_dsn()" in src)

tools = tools_source(ROOT)
m = re.search(r'elif name == "data":(.*?)\n    elif ', tools, re.S)
code = "\n".join(ln.split("#", 1)[0] for ln in (m.group(1) if m else "").splitlines())
check("3 the data branch exists and calls world_db.run_op with no pool",
      "world_db.run_op(args)" in code and "pool" not in code, code.strip()[:200])

print("RESULT: ALL PASS" if failed == 0 else f"RESULT: {failed} FAILED")
sys.exit(1 if failed else 0)
