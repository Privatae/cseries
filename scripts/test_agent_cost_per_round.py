#!/usr/bin/env python3
"""A dispatched agent's cost estimate prices each model call on its own
prompt, and the model picker shows a model's prompt-length price.

A model can publish prompt-length tiers (Claude Haiku 5.5: a prompt of
100,000 tokens or more pays a second, higher rate set for the whole call;
ModelPrice.tier_for). The estimator judges the tier on the prompt it is
handed. The agent tray's estimate (agent_dispatch._est_cost) was handed the
run's tokens summed over every round, so three 40k-token rounds read as one
120k prompt and the whole run was priced at the higher rates, up to five
times the vendor's bill. A Host turn is already priced call by call
(inference._tiered_turn_cost); the agent run now is too.

  A  run_scoped_agent returns each round's own prompt and reply length
     ("calls"), adding up to its tokens_in / tokens_out;
  B  the tray's estimate prices those rounds one by one: three 40k rounds of
     a tiered model cost three base-rate calls, one 120k round costs the
     tier, and a list that does not add up to the totals falls back to the
     totals;
  C  the coding-engine model list priced from the OpenRouter catalog carries
     the tiers with the base rates (inference.or_price_fields), where it
     copied the base and cache rates only;
  D  the picker (dashboard/base/js/model-picker.js, run in node) shows the
     tier's price beside the base price, in the catalog rows, the provider
     rows and the coding-engine model list.

No pod, no DB, no model: the catalog cache is filled with a fixture row, the
agent's model is scripted, the pool is a stub.
Run: python3 scripts/test_agent_cost_per_round.py
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys

ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "brain")]

FAILS: list[str] = []


def check(name, ok, detail=""):
    print(f"[agent-cost-per-round] {'ok  ' if ok else 'FAIL'} {name}"
          + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# A fixture model with one prompt-length tier (invented rates, the shape
# _or_price_tiers writes): base $1/$5 per 1M, $5/$25 from 100,000 tokens.
MODEL = "testvendor/tiered-model"
BASE_IN, BASE_OUT = 1e-6, 5e-6
TIER_IN, TIER_OUT = 5e-6, 25e-6
ROW = {"id": MODEL, "name": "Tiered", "provider": "openrouter",
       "input_per_token": BASE_IN, "output_per_token": BASE_OUT,
       "cache_read_per_token": 1e-7,
       "price_tiers": [{"min_prompt_tokens": 100_000,
                        "input_per_token": TIER_IN, "output_per_token": TIER_OUT}]}


class _Pool:
    async def execute(self, *a, **k):
        return "UPDATE 1"

    async def fetch(self, *a, **k):
        return []

    async def fetchval(self, *a, **k):
        return None

    async def fetchrow(self, *a, **k):
        return None


def _schema(name):
    return {"type": "function", "function": {
        "name": name, "description": "x", "parameters": {"type": "object", "properties": {}}}}


async def _scripted_run(sa, script):
    it = iter(script)

    async def fake_call_model(**kw):
        try:
            r = next(it)
        except StopIteration:
            r = {"content": "done"}
        base = {"tool_calls": None, "raw_message": {}, "tokens_used": 0,
                "prompt_tokens": 0, "completion_tokens": 0}
        return {**base, **r}

    async def fake_exec_meta(name, args, **kw):
        return {"status": "ok", "result": f"{name} ran"}

    async def fake_schemas(pool, eid, **kw):
        return [_schema("workspace_file")]

    async def fake_route(pool, eid, role):
        return {"provider": "openrtr", "model": MODEL, "base_url": None,
                "fallback_provider": None, "fallback_model": None}

    sa.call_model = fake_call_model
    sa._execute_meta_tool = fake_exec_meta
    sa._build_tool_schemas = fake_schemas
    sa.resolve_role_route = fake_route
    sa._META_TOOL_NAMES = {"workspace_file"}
    sa._BRIDGE_TOOL_NAMES = set()
    return await sa.run_scoped_agent(
        _Pool(), entity_id=1, task_prompt="t", tool_scope=["workspace_file"],
        grant=["read_context"], session_id=None, max_rounds=6)


def part_a_b():
    os.environ.pop("CSERIES_MAX_TOOL_ROUNDS", None)
    from server.routes import inference as INF
    INF._CATALOG_CACHE["data"] = {"openrouter_models": [dict(ROW)]}
    INF._CATALOG_CACHE["exp"] = float("inf")
    import mastercode.runtime.scoped_agent as sa
    from mastercode.runtime import agent_dispatch as AD

    print("A. the run reports each round's own length")
    tc = lambda cid: {"id": cid, "type": "function",  # noqa: E731
                      "function": {"name": "workspace_file", "arguments": "{}"}}
    out = asyncio.run(_scripted_run(sa, [
        {"tool_calls": [tc("c1")], "prompt_tokens": 40_000, "completion_tokens": 1_000},
        {"tool_calls": [tc("c2")], "prompt_tokens": 41_000, "completion_tokens": 1_000},
        {"content": "all done", "prompt_tokens": 42_000, "completion_tokens": 1_000},
    ]))
    calls = out.get("calls")
    check("run_scoped_agent returns one entry per model call, in order",
          calls == [{"in": 40_000, "out": 1_000}, {"in": 41_000, "out": 1_000},
                    {"in": 42_000, "out": 1_000}], repr(calls))
    check("...adding up to the run's totals",
          isinstance(calls, list) and sum(c["in"] for c in calls) == out.get("tokens_in")
          and sum(c["out"] for c in calls) == out.get("tokens_out"),
          f"{out.get('tokens_in')} / {out.get('tokens_out')}")

    print("B. the tray's estimate prices round by round")
    per_round = sum(n * BASE_IN + 1_000 * BASE_OUT for n in (40_000, 41_000, 42_000))
    rec = AD._finalize_record(out, "openrtr", MODEL)
    got = rec.get("est_cost_usd")
    check("three rounds under the tier's minimum cost three base-rate calls, "
          "not one 123k prompt at the tier's rates",
          got is not None and abs(got - per_round) < 1e-9,
          f"{got} vs {per_round} (the summed-prompt price is "
          f"{123_000 * TIER_IN + 3_000 * TIER_OUT})")
    one = AD._finalize_record({"result": "x", "tokens_in": 120_000, "tokens_out": 1_000,
                               "calls": [{"in": 120_000, "out": 1_000}], "model": MODEL},
                              "openrtr", MODEL)["est_cost_usd"]
    check("one round at or over the minimum pays the tier's rates",
          one is not None and abs(one - (120_000 * TIER_IN + 1_000 * TIER_OUT)) < 1e-9, one)
    off = AD._finalize_record({"result": "x", "tokens_in": 120_000, "tokens_out": 3_000,
                               "calls": [{"in": 40_000, "out": 1_000}], "model": MODEL},
                              "openrtr", MODEL)["est_cost_usd"]
    check("a list that does not add up to the totals is not used (the totals are priced)",
          off is not None and abs(off - (120_000 * TIER_IN + 3_000 * TIER_OUT)) < 1e-9, off)
    none = AD._finalize_record({"result": "x", "tokens_in": 10, "tokens_out": 1,
                                "calls": [{"in": 10, "out": 1}], "model": "no/such-model"},
                               "openrtr", "no/such-model")["est_cost_usd"]
    check("a model nothing prices is still unpriced (None), never $0", none is None, none)


def part_c():
    print("C. the coding-engine model list carries the tiers")
    from server.routes import inference as INF
    fields = getattr(INF, "or_price_fields", None)
    got = fields(ROW) if fields else {}
    check("the OpenRouter price join copies the base, cache and tier prices together",
          got.get("input_per_token") == BASE_IN and got.get("cache_read_per_token") == 1e-7
          and got.get("price_tiers") == ROW["price_tiers"], repr(got))
    if fields:
        got["price_tiers"][0]["input_per_token"] = 0
        check("...as a copy: editing a listed row never edits the cached catalog",
              ROW["price_tiers"][0]["input_per_token"] == TIER_IN)
        bare = fields({"id": "x/flat", "input_per_token": None, "output_per_token": None})
        check("...and a row with no published price stays unpriced, never zero",
              bare == {"input_per_token": None, "output_per_token": None}, repr(bare))
    src = open(os.path.join(ROOT, "server/routes/inference.py"), encoding="utf-8").read()
    body = src[src.index("async def _build_coding_matrix"):]
    body = body[:body.index("\nasync def ", 1) if "\nasync def " in body[1:] else len(body)]
    check("_build_coding_matrix prices its OpenRouter rows through or_price_fields",
          "or_price_fields(m)" in body and "m.update(or_prices[" in body)


NODE = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const a = src.indexOf('    function perM(v)');
const b = src.indexOf('    function formatCreated(');
const c = src.indexOf('    function flatten(c)');
const d = src.indexOf('\n    }\n', c) + 7;
const code = src.slice(a, b) + src.slice(src.indexOf('    function vendorOf('), d);
const f = new Function(code + '; return {formatPrice, priceTitle, flatten, '
    + 'tierText: typeof tierText === "function" ? tierText : null};')();
const row = JSON.parse(process.argv[2]);
const flat = f.flatten({openrouter_models: [row]})[0];
const tag = src.slice(src.indexOf('const priceTag = (mm) =>'));
const dm = src.slice(src.indexOf('const rows = dm.map('));
console.log(JSON.stringify({
    cell: f.formatPrice(flat),
    title: f.priceTitle(flat),
    plain: f.formatPrice({input_per_token: 1e-6, output_per_token: 5e-6}),
    tagUsesTiers: tag.slice(0, tag.indexOf('};')).includes('tierText(mm)'),
    dmCarries: dm.slice(0, dm.indexOf('}));')).includes('price_tiers: m.price_tiers'),
}));
"""


def part_d():
    print("D. the picker shows the tier's price")
    node = shutil.which("node")
    if not node:
        check("node is here to run the picker's price functions", False, "node not found")
        return
    p = subprocess.run([node, "-e", NODE, os.path.join(ROOT, "dashboard/base/js/model-picker.js"),
                        json.dumps(ROW)], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        check("the picker's price functions run in node", False, p.stderr[-400:])
        return
    r = json.loads(p.stdout)
    check("a catalog row shows the base price and the price from 100k tokens",
          r["cell"] == "$1 / $5; $5 / $25 from 100k tokens", r["cell"])
    check("...and its hover says the listed length's price applies to the whole call",
          "whole call" in r["title"], r["title"])
    check("a row with no tiers shows the base price alone, as before",
          r["plain"] == "$1 / $5", r["plain"])
    check("the provider rows (direct models) carry the tiers to the cell", r["dmCarries"])
    check("the coding-engine model list's price tag shows the tiers", r["tagUsesTiers"])


def main() -> int:
    part_a_b()
    part_c()
    part_d()
    if FAILS:
        print(f"[agent-cost-per-round] FAIL ({len(FAILS)} failing)")
        return 1
    print("[agent-cost-per-round] PASS (0 failing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
