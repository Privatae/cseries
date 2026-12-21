#!/usr/bin/env python3
"""Gate: the Circles card gate waits on what the page does, with one budget.

scripts/test_circles_cards.py runs in the pool of browser gates, where the
box is loaded. It used to fail a different 3, 5, 8, 10, 15 or 20 s wait each
run (the nudge line in PII mode, a reload's first draw, the Support card's
first paint, a tab turning) and passed alone on the same tree. Every one of
those waits already ends the moment its condition holds; only the number was
wrong, because each author had picked one for an idle machine.

The rule, kept in the file by WAIT_MS / WAIT_S: a wait for something the page
or the fake Host will do takes that one budget. A check whose claim IS a time
("within 0.6 s", "the poll runs every 15 s") keeps its own window and says so
with a `# window: <why>` comment on the line.

This reads the file and runs nothing. It fails when a numeric `timeout=` or
`secs=` is passed to any call without such a comment, or when the default of
`wait_for` is not the budget.

    python3 scripts/test_circles_cards_waits.py [path-to-test_circles_cards.py]
"""
import ast
import io
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILED = []


def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + ("" if cond else f"  [{str(detail)[:600]}]"))
    if not cond:
        FAILED.append(label)


def literal_windows(source: str) -> tuple[list[tuple[int, str, object]], list[tuple[int, str, object]]]:
    """(unexplained, explained): the numeric timeout=/secs= keyword arguments
    of calls, each as (line, keyword, value); explained ones carry a
    `# window:` comment on their line."""
    tree = ast.parse(source)
    comments = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            comments[tok.start[0]] = tok.string
    bad, ok = [], []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg in ("timeout", "secs") and isinstance(kw.value, ast.Constant) \
                    and isinstance(kw.value.value, (int, float)) and not isinstance(kw.value.value, bool):
                row = (kw.value.lineno, kw.arg, kw.value.value)
                (ok if "window:" in comments.get(kw.value.lineno, "") else bad).append(row)
    return sorted(bad), sorted(ok)


def default_of_wait_for(source: str):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == "wait_for":
            names = [a.arg for a in node.args.args]
            d = node.args.defaults
            default = dict(zip(names[len(names) - len(d):], d))
            v = default.get("secs")
            return ast.unparse(v) if v is not None else None
    return None


# The checker itself: it must be able to fail.
SAMPLE = '''
WAIT_MS = 30_000
WAIT_S = WAIT_MS / 1000
def wait_for(cond, secs=10.0, step=0.1): pass
expect(x).to_be_visible(timeout=5_000)
wait_for(f, secs=8)
wait_for(f, secs=0.6)  # window: latency claim
expect(x).to_be_visible(timeout=WAIT_MS)
wait_for(f, secs=WAIT_S)
page.wait_for_timeout(300)
'''
_bad, _ok = literal_windows(SAMPLE)
check("the checker names a literal timeout and a literal secs, and passes a commented window, a budget and a sleep",
      [(b[1], b[2]) for b in _bad] == [("timeout", 5000), ("secs", 8)] and [(o[1], o[2]) for o in _ok] == [("secs", 0.6)],
      (_bad, _ok))
check("the checker reads the default of wait_for", default_of_wait_for(SAMPLE) == "10.0", default_of_wait_for(SAMPLE))

path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "scripts" / "test_circles_cards.py"
src = path.read_text()
bad, explained = literal_windows(src)
check(f"{path.name}: no wait takes a numeric timeout=/secs= without saying its claim is a time "
      f"({len(bad)} do)", not bad, "; ".join(f"line {ln} {k}={v}" for ln, k, v in bad[:12]))
check(f"{path.name}: a wait without secs= takes the budget", default_of_wait_for(src) == "WAIT_S",
      default_of_wait_for(src))
check(f"{path.name}: the budget is 30 s, Playwright's own default for an action",
      "WAIT_MS = 30_000" in src and "WAIT_S = WAIT_MS / 1000" in src)
check(f"{path.name}: every kept window says why (at least a few words)",
      all(len(src.splitlines()[ln - 1].split("window:", 1)[1].strip()) >= 12 for ln, _k, _v in explained),
      explained)

if FAILED:
    print(f"\n{len(FAILED)} FAILED")
    sys.exit(1)
print(f"\nPASS circles_cards_waits ({len(explained)} windows kept for a time claim)")
